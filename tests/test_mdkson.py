import pytest

from mdkson import check_roundtrip, flatten_sections, kson_to_data, markdown_to_kson, parse_markdown, to_markdown

SAMPLE = """---
type: Evergreen Note
title: "Psalm 90:12"
status: draft
tags:
  - scripture
count: 3
draft: false
---
Intro prose with [a link](other.md).

# Psalm 90:12

Text.

```python
print("%% not an embed end")
```

## Related

- [Other](other.md)
"""


def test_parse_sections_and_links():
    data = parse_markdown(SAMPLE)
    assert data["meta"]["title"] == "Psalm 90:12"
    assert data["meta"]["count"] == 3 and data["meta"]["draft"] is False  # typed, not strings
    assert [s["heading"] for s in flatten_sections(data["sections"])] == [None, "Psalm 90:12", "Related"]
    # Nesting is structural: the H2 lives under the H1, not beside it.
    assert data["sections"][1]["children"][0]["heading"] == "Related"
    assert data["sections"][0]["children"] == []  # preamble is a root sibling, not a parent
    # Each embed carries its own heading line, so it reads as standalone markdown.
    assert data["sections"][1]["content"].startswith("# Psalm 90:12")
    assert data["sections"][1]["children"][0]["content"].startswith("## Related")
    assert data["links"] == ["other.md", "other.md"]


def test_kson_is_valid_and_embeds_survive():
    kson = markdown_to_kson(SAMPLE)
    data = kson_to_data(kson)
    assert "%markdown" in kson
    assert 'print("%% not an embed end")' in data["sections"][1]["content"]


def test_roundtrip_fixed_point():
    assert check_roundtrip(SAMPLE)
    rendered = to_markdown(kson_to_data(markdown_to_kson(SAMPLE)))
    assert rendered.startswith("---\ntype: Evergreen Note")
    assert "# Psalm 90:12" in rendered and "## Related" in rendered


def test_no_frontmatter_and_empty_body():
    assert check_roundtrip("just prose\n")
    assert kson_to_data(markdown_to_kson(""))["sections"] == []


def test_long_prose_wrapped_and_blank_lines_indented():
    long = "# T\n\n" + " ".join(["word"] * 40) + "\n\n- a very long list item " + "x " * 40 + "\n"
    kson = markdown_to_kson(long)
    data = kson_to_data(kson)
    content_lines = data["sections"][0]["content"].splitlines()
    assert all(len(ln) <= 72 for ln in content_lines[:4])  # prose hard-wrapped
    assert "\n        \n" in kson or "\n      \n" in kson  # blank embed lines carry indent
    assert check_roundtrip(long)


def test_leading_nbsp_becomes_tab():
    text = "para\n\n\xa0\xa0\xa0\xa0indented line\n  two spaces kept\nmid\xa0line untouched\n"
    data = parse_markdown(text)
    content = data["sections"][0]["content"]
    assert "\n\tindented line" in content
    assert "\n  two spaces kept" in content
    assert "mid\xa0line untouched" in content
    assert check_roundtrip(text)


def headings(text):
    return [(s["level"], s["heading"]) for s in flatten_sections(parse_markdown(text)["sections"])]


def test_edge_skipped_levels_nest_under_nearest_shallower():
    text = "# A\n\n## B\n\n#### D (skips H3)\n\n### C\n\n# E\n"
    flat = headings(text)
    assert flat == [(1, "A"), (2, "B"), (4, "D (skips H3)"), (3, "C"), (1, "E")]
    roots = parse_markdown(text)["sections"]
    assert [r["heading"] for r in roots] == ["A", "E"]
    assert [c["heading"] for c in roots[0]["children"][0]["children"]] == ["D (skips H3)", "C"]
    assert check_roundtrip(text)


def test_edge_first_heading_is_h3():
    assert headings("### deep start\n\ntext\n") == [(3, "deep start")]
    assert check_roundtrip("### deep start\n\ntext\n")


def test_edge_duplicate_headings_kept_separate():
    text = "# A\n\n## Same\n\none\n\n## Same\n\ntwo\n"
    roots = parse_markdown(text)["sections"]
    assert [c["content"] for c in roots[0]["children"]] == [
        "## Same\n\none",
        "## Same\n\ntwo",
    ]
    assert check_roundtrip(text)


def test_edge_heading_lookalikes_are_not_headings():
    text = (
        "# Real\n\n"
        "```python\n# comment, not a heading\nx = 1\n```\n\n"
        "> # quoted, not a heading\n\n"
        "- # list item, not a heading\n\n"
        "    # indented code, not a heading\n"
    )
    assert headings(text) == [(1, "Real")]
    assert check_roundtrip(text)


def test_edge_trailing_hashes_and_csharp():
    text = "## Closed ##\n\n## C#\n\n"
    assert headings(text) == [(2, "Closed"), (2, "C#")]
    assert check_roundtrip(text)


def test_edge_percent_percent_and_fences_survive():
    text = "# A\n\nliteral %% in prose\n\n```\n%% inside fence\n```\n"
    data = kson_to_data(markdown_to_kson(text))
    content = data["sections"][0]["content"]
    assert "literal %% in prose" in content
    assert "%% inside fence" in content
    assert check_roundtrip(text)


def test_edge_empty_sections_and_preamble_only():
    assert headings("# A\n\n# B\n") == [(1, "A"), (1, "B")]
    assert check_roundtrip("# A\n\n# B\n")
    assert headings("just prose, no headings\n") == [(0, None)]
    assert check_roundtrip("just prose, no headings\n")
    assert check_roundtrip("")


def test_edge_frontmatter_types_and_nesting():
    text = (
        "---\n"
        "title: T\n"
        "when: 2026-01-02\n"
        "nothing: null\n"
        "nested:\n  a: 1\n  b: [x, y]\n"
        "---\n# H\n\nbody\n"
    )
    meta = parse_markdown(text)["meta"]
    assert str(meta["when"]) == "2026-01-02"
    assert meta["nothing"] is None
    assert meta["nested"] == {"a": 1, "b": ["x", "y"]}
    assert kson_to_data(markdown_to_kson(text))["meta"]["nested"]["b"] == ["x", "y"]
    assert check_roundtrip(text)


def test_edge_table_and_hr_do_not_split_frontmatter():
    text = "---\ntitle: T\n---\n# H\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n---\n\nafter hr\n"
    assert headings(text) == [(1, "H")]
    assert "| a | b |" in parse_markdown(text)["sections"][0]["content"]
    assert check_roundtrip(text)


def test_edge_long_url_and_unicode_not_wrapped_or_mangled():
    url = "https://example.com/" + "a" * 120
    text = f"# H 🎉\n\nsee {url} end\n"
    data = kson_to_data(markdown_to_kson(text))
    assert url in data["sections"][0]["content"]
    assert data["sections"][0]["heading"] == "H 🎉"
    assert check_roundtrip(text)


def test_edge_heading_with_link_cleaned_field_raw_content():
    text = (
        '## Delta function [\u200b](https://example.com/delta\\#fn "Direct link")\n\n'
        "body\n\n"
        "## See [the docs](https://example.com/docs) now\n"
    )
    sections = parse_markdown(text)["sections"]
    assert sections[0]["heading"] == "Delta function"
    assert sections[0]["content"].startswith("## Delta function [\u200b](https://example.com/delta\\#fn")
    assert sections[1]["heading"] == "See the docs now"
    assert "https://example.com/delta\\#fn" in parse_markdown(text)["links"][0] or \
        "https://example.com/delta\\#fn" in str(parse_markdown(text)["links"])
    assert check_roundtrip(text)


def test_edge_truncated_link_in_heading_cleaned():
    # Scraped heading cut off mid-link: no closing paren in the source.
    text = '### Query data [\u200b](https://example.com/x\\#frag "Direct link to Que\n\nbody\n'
    sections = parse_markdown(text)["sections"]
    assert sections[0]["heading"] == "Query data"
    assert "https://example.com" not in sections[0]["heading"]
    assert check_roundtrip(text)


def test_invalid_kson_raises():
    with pytest.raises(ValueError):
        kson_to_data("a: [1,\n")
