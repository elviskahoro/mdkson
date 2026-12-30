# mdkson

Markdown ↔ KSON conversion for note vaults: frontmatter becomes typed
`meta`, link targets are collected into `links`, and the body becomes a
nested `sections` tree whose nodes carry their raw markdown heading line
plus prose/code/table content in `%markdown` embed blocks. Output is
delimited KSON with a uniform two-space indent.

```python
from mdkson import markdown_to_kson, kson_to_data, to_markdown

kson = markdown_to_kson(md_text)
md_again = to_markdown(kson_to_data(kson))
```

CLI: `kson-notes convert|render|check|query ...` (see `mdkson.core`).

Consumers: the Obsidian vault (`src/kson_notes.py` shim) and the zotero
projector (`scripts/documents/project_to_obsidian.py`).
