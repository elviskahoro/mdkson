# mdkson

Markdown ↔ KSON conversion for note vaults: frontmatter becomes typed
`meta`, link targets are collected into `links`, and the body becomes a
nested `sections` tree whose nodes carry their raw markdown heading line
plus prose/code/table content in `%markdown` embed blocks. Output is
delimited KSON with a uniform two-space indent.

## Generic documents

Documents without a `sections` tree carry the markdown body verbatim
under the single body key `markdown`; every other top-level field is
metadata. Rendering such a document pulls `markdown` verbatim
(`--with-frontmatter` prepends the other fields as YAML frontmatter).
`sections` wins when both shapes are present; a document with neither
is an error. Generic writes (`convert --generic`,
`markdown_to_kson(text, generic=True)`) store the body as a `markdown`
embed and emit plain KSON style (the delimited spelling is
`%markdown … %%`, plain is `$markdown … $$`; both parse identically).

```python
from mdkson import markdown_to_kson, kson_to_data, to_markdown

kson = markdown_to_kson(md_text)
md_again = to_markdown(kson_to_data(kson))

flat_kson = markdown_to_kson(md_text, generic=True)
body_only = to_markdown(kson_to_data(flat_kson))
```

CLI: `kson-notes convert|render|check|query ...` (see `mdkson.core`).

Consumers: the Obsidian vault (`src/kson_notes.py` shim) and the zotero
projector (`scripts/documents/project_to_obsidian.py`).
