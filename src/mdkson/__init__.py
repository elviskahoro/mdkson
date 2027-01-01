"""mdkson: markdown <-> KSON note conversion and queries."""

from mdkson.core import (
    BODY_KEY,
    Embed,
    body_of,
    check_kson_roundtrip,
    check_roundtrip,
    flatten_sections,
    is_generic,
    kson_to_data,
    main,
    markdown_to_kson,
    meta_of,
    parse_markdown,
    query_notes,
    to_kson,
    to_markdown,
)

__all__ = [
    "BODY_KEY",
    "Embed",
    "body_of",
    "check_kson_roundtrip",
    "check_roundtrip",
    "flatten_sections",
    "is_generic",
    "kson_to_data",
    "main",
    "markdown_to_kson",
    "meta_of",
    "parse_markdown",
    "query_notes",
    "to_kson",
    "to_markdown",
]
