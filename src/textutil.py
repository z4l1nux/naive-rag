"""Small text helpers shared by the routes, the parsers and the RAG pipeline."""

from __future__ import annotations

import re

# PostgreSQL text columns cannot hold NUL, and a lone surrogate (what a PDF extractor or a sloppy
# JSON client can produce) cannot be encoded as UTF-8.  Either one would surface much later, as
# a 500 from the database driver or from the JSON encoder, so they are removed at the door.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")

# Zero-width and invisible formatting characters.  They have no business inside a tag name, so
# `<con​text>` is treated like `<context>` when we look for tags that could break the prompt.
INVISIBLE = "­​‌‍‎‏⁠﻿"


def clean_text(value: str) -> str:
    """Remove NUL characters and lone surrogates; everything else is left untouched."""
    return _UNSTORABLE.sub("", value)


def redact_url(url: str) -> str:
    """Hide ``user:password@`` in a URL so it can safely appear in an error message."""
    return re.sub(r"(?<=//)[^/@\s]*@", "", url)
