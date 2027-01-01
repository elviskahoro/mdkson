#!/usr/bin/env python3
"""Markdown notes as KSON: md -> kson -> md, plus queries over the KSON.

Canonical implementation of the mdkson library. The Obsidian vault
(src/kson_notes.py) and the zotero projector both depend on this package;
VAULT_ROOT below is only used to locate the bundled ksonctl when running
inside the vault checkout and to relativize query result paths.

KSON is the source of truth. A note is one KSON object:

    meta: { ...frontmatter as typed values... }
    links: [<md link targets, derived from body, for querying>]
    sections:
      - heading: 'Psalm 90:12'      # null for prose before the first heading
        level: 1
        content: %markdown
          # Heading            <- the section's own heading line, verbatim
          ...verbatim markdown body chunk...
          %%

Section bodies stay verbatim markdown inside embed blocks, so rendering
back to .md is lossless (modulo frontmatter re-serialization) and fenced
code keeps its language tag inside the embed. Querying parses the KSON
to JSON (via the bundled ksonctl / kson-lang, the same API mojo-kson
mirrors) and filters on meta fields, section headings, links, or text.

Generic documents (no ``sections``) carry the markdown body verbatim
under the single body key ``markdown``; every other top-level field is
metadata. Rendering a generic document pulls ``markdown`` verbatim
(frontmatter only with ``with_frontmatter=True``); ``sections`` wins
when both shapes are present, and a document with neither is an error.
Generic writes use plain KSON style (the corpus-canonical style);
sections writes keep the delimited style for vault compatibility.

Usage:
    python3 src/kson_notes.py convert path/to/note.md [--replace]
    python3 src/kson_notes.py render  path/to/note.kson [--write]
    python3 src/kson_notes.py query   knowledge/domains/spiritual \
        [--where type="Bible Passage Reference"] [--search entrust] [--tag x]
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

VAULT_ROOT = Path(__file__).resolve().parents[2]


def _find_ksonctl() -> Path:
    """Locate the bundled ksonctl: $MDKSON_KSONCTL, then an .agents skill
    directory at or above the cwd (the Obsidian vault layout), then PATH."""
    import os
    import shutil

    env = os.environ.get("MDKSON_KSONCTL")
    if env:
        return Path(env)
    for parent in [Path.cwd(), *Path.cwd().parents]:
        candidate = parent / ".agents/skills/kson/scripts/ksonctl.py"
        if candidate.is_file():
            return candidate
    vendored = Path(__file__).with_name("_vendor") / "ksonctl.py"
    if vendored.is_file():
        return vendored
    found = shutil.which("ksonctl")
    return Path(found) if found else vendored


KSONCTL = _find_ksonctl()
LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


class Embed(str):
    """A string rendered as a KSON embed block with this tag."""

    def __new__(cls, content: str, tag: str = "markdown"):
        obj = super().__new__(cls, content)
        obj.tag = tag
        return obj


def split_frontmatter(text: str) -> tuple[dict, str]:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            meta = yaml.safe_load(text[4:end]) or {}
            if not isinstance(meta, dict):
                raise ValueError("frontmatter is not a mapping")
            return meta, text[end + 5:]
    return {}, text


def _wrap_prose(lines: list[str], width: int = 72) -> list[str]:
    """Hard-wrap plain paragraph lines so every visual line of an embed
    starts at the same column (editor soft-wrap would flush continuations
    to the gutter). Fences, tables, lists, headings, and indented lines
    are left alone."""
    import textwrap

    out: list[str] = []
    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
        plain = (
            not in_fence
            and line.strip()
            and not line[0].isspace()
            and not line.startswith(("#", "-", "*", "+", "|", ">", "```"))
            and not re.match(r"^\d+[.)]\s", line)
        )
        if plain and len(line) > width:
            out.extend(
                textwrap.wrap(
                    line, width=width, break_long_words=False, break_on_hyphens=False
                )
            )
        else:
            out.append(line)
    return out


def _normalize_leading_ws(lines: list[str]) -> list[str]:
    """Express intentional leading indent as tabs.

    Runs of spaces/non-breaking spaces at the start of a prose line are
    collapsed to tab stops (4 columns = 1 tab); shorter indents and all
    fenced/code lines are left untouched. Mid-line whitespace is never
    modified.
    """
    out: list[str] = []
    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if in_fence or not line or line[0] not in " \t\xa0":
            out.append(line)
            continue
        width = 0
        i = 0
        while i < len(line) and line[i] in " \t\xa0":
            if line[i] == "\t":
                width += 4 - (width % 4)
            else:
                width += 1
            i += 1
        if width >= 4:
            out.append("\t" * (width // 4) + " " * (width % 4) + line[i:])
        else:
            out.append(line)
    return out


def _clean_heading(raw: str) -> str:
    """Plain-text form of a heading for the queryable `heading` field:
    inline links/images reduce to their anchor text and zero-width
    characters are dropped. The embed keeps the raw heading line."""
    # Complete links first; the `.*` alternative also swallows a truncated
    # link with no closing paren (seen in scraped headings).
    text = re.sub(r"!?\[([^\]]*)\]\((?:[^)]*\)|.*)", r"\1", raw)
    text = text.replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", text).strip() or text.strip("\u200b\ufeff ")


def _section(heading, level, lines) -> dict:
    # The raw heading line lives inside `content` too, so each embed reads
    # as standalone markdown; `heading` is the cleaned, queryable field.
    body = "\n".join(_wrap_prose(_normalize_leading_ws(lines))).strip("\n")
    if heading is not None and level > 0:
        body = f"{'#' * level} {heading}" + (f"\n\n{body}" if body else "")
    return {
        "heading": _clean_heading(heading) if heading is not None else None,
        "level": level,
        "content": Embed(body, "markdown"),
        "children": [],
    }


def parse_markdown(text: str, generic: bool = False) -> dict:
    """Parse markdown into meta + a *tree* of sections.

    With ``generic=True``: frontmatter fields spread to the top level
    and the body is stored verbatim under ``markdown`` (no sections,
    no derived links).

    Nesting is structural, not just the `level` number: a heading nests
    under the nearest preceding heading of a shallower level, so sorting
    or filtering a `children` list can never orphan a subsection from
    its parent. A section's `content` is the prose between its heading
    and its first child heading.
    """
    meta, body = split_frontmatter(text)
    if generic:
        return {**meta, BODY_KEY: Embed(body.strip("\n"), "markdown")}
    roots: list[dict] = []
    stack: list[dict] = []  # open sections, shallowest first
    current: dict = {"heading": None, "level": 0, "lines": []}
    in_fence = False

    def flush(node: dict) -> None:
        content = "\n".join(node["lines"]).strip("\n")
        if node["heading"] is None and not content.strip():
            return
        section = _section(node["heading"], node["level"], node["lines"])
        if section["heading"] is None:  # preamble: a root sibling, never a parent
            roots.append(section)
            return
        while stack and stack[-1]["level"] >= section["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(section)
        else:
            roots.append(section)
        stack.append(section)

    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else re.match(r"^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$", line)
        if heading:
            if current["heading"] is not None or current["lines"]:
                flush(current)
            current = {
                "heading": heading.group(2),
                "level": len(heading.group(1)),
                "lines": [],
            }
        else:
            current["lines"].append(line)
    flush(current)
    links = [m.group(2) for m in LINK_RE.finditer(body)]
    return {"meta": meta, "links": links, "sections": roots}


BODY_KEY = "markdown"


def is_generic(data: dict) -> bool:
    """True for the flat shape: body under BODY_KEY, no sections tree."""
    return "sections" not in data and BODY_KEY in data


def meta_of(data: dict) -> dict:
    """Metadata fields of either shape: ``meta`` wrapper, else top-level
    fields minus the body key (generic shape)."""
    if isinstance(data.get("meta"), dict):
        return data["meta"]
    return {k: v for k, v in data.items() if k != BODY_KEY}


def body_of(data: dict) -> str | None:
    """Verbatim markdown body of a generic document, else None."""
    body = data.get(BODY_KEY)
    return body if isinstance(body, str) else None


def _derived_headings(body: str) -> list[str]:
    headings: list[str] = []
    in_fence = False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            m = re.match(r"^#{1,6}\s+(.*?)(?:\s+#+)?\s*$", line)
            if m:
                headings.append(m.group(1))
    return headings


def flatten_sections(sections: list[dict]) -> list[dict]:
    """Depth-first preorder: the document order of a section tree."""
    flat: list[dict] = []
    for section in sections or []:
        flat.append(section)
        flat.extend(flatten_sections(section.get("children") or []))
    return flat


def _scalar(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return json.dumps(str(value), ensure_ascii=False)


def _emit_delimited(value, level: int) -> list[str]:
    """Delimited style with a uniform 2-space step per nesting level.

    The first returned line is bare (the caller prefixes `key: ` or `- `);
    the rest carry absolute indentation. Brackets make misindentation
    cosmetic rather than a parse error, unlike plain style.
    """
    pad = "  " * level
    child = "  " * (level + 1)
    if isinstance(value, Embed):
        lines = [f"%{value.tag}"]
        # Blank lines carry the embed indent too, so the column never breaks.
        lines += [child + ln.replace("%%", "%\\%") for ln in str(value).splitlines()]
        lines.append(child + "%%")
        return lines
    if isinstance(value, dict):
        if not value:
            return ["{}"]
        lines = ["{"]
        for key, val in value.items():
            sub = _emit_delimited(val, level + 1)
            k = json.dumps(str(key), ensure_ascii=False)
            lines.append(child + f"{k}: " + sub[0])
            lines.extend(sub[1:])
        lines.append(pad + "}")
        return lines
    if isinstance(value, list):
        if not value:
            return ["<>"]
        lines = ["<"]
        for item in value:
            sub = _emit_delimited(item, level + 1)
            lines.append(child + "- " + sub[0])
            lines.extend(sub[1:])
        lines.append(pad + ">")
        return lines
    return [_scalar(value)]


def _format_plain(text: str) -> str:
    """Reflow delimited KSON to plain style via the vendored ksonctl.

    Style is formatting only (both parse identically); if the formatter
    is unavailable the delimited text is returned unchanged."""
    try:
        proc = subprocess.run(
            [str(KSONCTL), "format", "-", "--style", "plain"],
            input=text, capture_output=True, text=True, timeout=120,
        )
    except Exception:
        return text
    if proc.returncode != 0 or not proc.stdout.strip():
        return text
    return proc.stdout


def to_kson(data: dict, style: str | None = None) -> str:
    """Serialize data as KSON. Style defaults to plain for generic
    documents and delimited for sections documents (vault compat)."""
    text = "\n".join(_emit_delimited(data, 0)) + "\n"
    if style is None:
        style = "plain" if is_generic(data) else "delimited"
    return _format_plain(text) if style == "plain" else text


def _frontmatter(meta: dict) -> str:
    dumped = yaml.safe_dump(
        meta, allow_unicode=True, sort_keys=False,
        width=10 ** 9, default_flow_style=False,
    ).rstrip("\n")
    return f"---\n{dumped}\n---"


def to_markdown(data: dict, with_frontmatter: bool = False) -> str:
    if "sections" not in data:
        body = body_of(data)
        if body is None:
            raise ValueError(
                f"document has neither 'sections' nor a string "
                f"'{BODY_KEY}' key; nothing to render as markdown"
            )
        parts: list[str] = []
        if with_frontmatter:
            meta = meta_of(data)
            if meta:
                parts.append(_frontmatter(meta))
        parts.append(body.rstrip("\n"))
        return "\n\n".join(p for p in parts if p != "") + "\n"
    meta = data.get("meta") or {}
    parts: list[str] = []
    if meta:
        parts.append("---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).rstrip("\n") + "\n---")
    for section in flatten_sections(data.get("sections", [])):
        body = str(section.get("content") or "").strip("\n")
        level = int(section.get("level") or 0)
        heading = section.get("heading")
        chunk = ""
        heading_line = f"{'#' * level} {heading}" if heading is not None and level > 0 else None
        first_line = body.splitlines()[0] if body else ""
        if heading_line and re.match(rf"^{'#' * level}\s+", first_line):
            chunk += body + "\n"  # raw heading already inside content; don't duplicate
        elif heading_line:
            chunk += heading_line + "\n"
            if body:
                chunk += "\n" + body + "\n"
        else:
            chunk += body + "\n"
        parts.append(chunk.rstrip("\n"))
    return "\n\n".join(p for p in parts if p != "") + "\n"


def kson_to_data(text: str) -> dict:
    """Parse KSON via ksonctl (-> JSON, embeds become plain strings)."""
    proc = subprocess.run(
        [str(KSONCTL), "json", "-"], input=text, capture_output=True, text=True
    )
    if proc.returncode != 0:
        raise ValueError(f"KSON parse failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("top-level KSON value is not an object")
    return data


def markdown_to_kson(text: str, generic: bool = False) -> str:
    return to_kson(parse_markdown(text, generic=generic))


def check_roundtrip(text: str, generic: bool = False) -> bool:
    """md -> kson -> md -> kson -> md must be a fixed point, and the
    rendered markdown must re-parse to the same KSON data. Generic
    mode renders with frontmatter so metadata survives the loop."""
    render = lambda d: to_markdown(d, with_frontmatter=generic)
    once = render(kson_to_data(markdown_to_kson(text, generic=generic)))
    twice = render(kson_to_data(markdown_to_kson(once, generic=generic)))
    return once == twice


def check_kson_roundtrip(text: str) -> bool:
    """kson -> md -> kson -> md must reach a fixed point on the second
    render (first render reserializes frontmatter once)."""
    data = kson_to_data(text)
    generic = is_generic(data)
    once = to_markdown(data, with_frontmatter=generic)
    twice = to_markdown(
        kson_to_data(markdown_to_kson(once, generic=generic)),
        with_frontmatter=generic,
    )
    return once == twice


def query_notes(root: Path, where: dict[str, str], search: str | None,
                tag: str | None, has_heading: str | None) -> list[dict]:
    hits = []
    root = root.resolve()
    for path in sorted(root.rglob("*.kson")):
        try:
            data = kson_to_data(path.read_text(encoding="utf-8"))
        except Exception as exc:  # keep going; report at the end
            print(f"WARN skip {path}: {exc}", file=sys.stderr)
            continue
        meta = meta_of(data)
        if any(str(meta.get(k)) != v for k, v in where.items()):
            continue
        if tag and tag not in (meta.get("tags") or []):
            continue
        if "sections" in data:
            sections = flatten_sections(data.get("sections") or [])
            headings = [s.get("heading") for s in sections if s.get("heading")]
            haystacks = [str(s.get("content") or "") for s in sections]
            links = data.get("links") or []
        elif (body := body_of(data)) is not None:
            headings = _derived_headings(body)
            haystacks = [body]
            links = [m.group(2) for m in LINK_RE.finditer(body)]
        else:
            print(f"WARN skip {path}: neither 'sections' nor '{BODY_KEY}' key", file=sys.stderr)
            continue
        if has_heading and not any(
            has_heading.lower() in str(h).lower() for h in headings
        ):
            continue
        if search and not any(search.lower() in h.lower() for h in haystacks):
            continue
        hits.append({
            "path": str(path.relative_to(Path.cwd())) if path.is_relative_to(Path.cwd()) else str(path),
            "meta": meta,
            "headings": headings,
            "links": links,
        })
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("convert", help="markdown -> KSON (alongside by default)")
    p.add_argument("paths", nargs="+")
    p.add_argument("--replace", action="store_true", help="delete the .md after writing .kson")
    p.add_argument("--generic", action="store_true",
                   help="flat shape: frontmatter at top level, body under 'markdown' (plain style)")

    p = sub.add_parser("render", help="KSON -> markdown on demand")
    p.add_argument("path")
    p.add_argument("--write", action="store_true", help="write .md beside the .kson instead of stdout")
    p.add_argument("--with-frontmatter", action="store_true",
                   help="generic docs: prepend top-level fields as frontmatter (default: body only)")

    p = sub.add_parser("check", help="round-trip check .md or .kson files (--generic for .md)")
    p.add_argument("paths", nargs="+")
    p.add_argument("--generic", action="store_true", help="treat .md inputs as generic shape")

    p = sub.add_parser("query", help="query KSON notes under a directory")
    p.add_argument("root")
    p.add_argument("--where", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--search")
    p.add_argument("--tag")
    p.add_argument("--heading")
    p.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "convert":
        for raw in args.paths:
            src = Path(raw)
            kson_path = src.with_suffix(".kson")
            kson_path.write_text(
                markdown_to_kson(src.read_text(encoding="utf-8"), generic=args.generic),
                encoding="utf-8",
            )
            print(f"{src} -> {kson_path}")
            if args.replace:
                src.unlink()
        return 0

    if args.cmd == "render":
        src = Path(args.path)
        data = kson_to_data(src.read_text(encoding="utf-8"))
        rendered = to_markdown(data, with_frontmatter=args.with_frontmatter)
        if args.write:
            out = src.with_suffix(".md")
            out.write_text(rendered, encoding="utf-8")
            print(f"{src} -> {out}")
        else:
            sys.stdout.write(rendered)
        return 0

    if args.cmd == "check":
        failed = False
        for raw in args.paths:
            path = Path(raw)
            text = path.read_text(encoding="utf-8")
            try:
                if path.suffix == ".kson":
                    ok = check_kson_roundtrip(text)
                else:
                    ok = check_roundtrip(text, generic=args.generic)
            except Exception as exc:
                print(f"FAIL {raw}: {exc}", file=sys.stderr)
                ok = False
            print(f"{'OK ' if ok else 'FAIL'} {raw}")
            failed = failed or not ok
        return 1 if failed else 0

    if args.cmd == "query":
        where = dict(item.split("=", 1) for item in args.where)
        hits = query_notes(Path(args.root), where, args.search, args.tag, args.heading)
        if args.json:
            print(json.dumps(hits, indent=2, ensure_ascii=False))
        else:
            for hit in hits:
                title = (hit["meta"] or {}).get("title", "")
                print(f"{hit['path']}  {title}")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
