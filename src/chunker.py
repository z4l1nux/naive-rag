"""Recursive character text splitter — the "chunking" step of the pipeline."""

from __future__ import annotations

import re

# Separators tried in order — from coarsest to finest grain.
_SEPARATORS = ["\n\n", "\n", ". ", " "]

# Chunks this short are noise (page numbers, stray headings) and are dropped.
MIN_CHUNK_CHARS = 10


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """
    Split ``text`` into chunks of at most ``size`` characters.

    Consecutive chunks share roughly ``overlap`` characters of context.  The splitter
    prefers natural boundaries (paragraph > line > sentence > word) and only cuts in
    the middle of a word when a single "word" is longer than ``size`` (think of a
    long URL or a base64 blob).

    ``overlap`` may not exceed half of ``size``: beyond that, every chunk would repeat
    most of the previous one and the number of embeddings you pay for explodes.

    Raises ``ValueError`` for impossible parameters.
    """
    if size < 1:
        raise ValueError("size must be at least 1")
    if not 0 <= overlap <= size // 2:
        raise ValueError("overlap must be between 0 and half of size")

    normalized = text.replace("\r\n", "\n")
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()

    if not normalized:
        return []
    if len(normalized) <= size:
        return [normalized]

    chunks = _split(normalized, _SEPARATORS, size, overlap)
    chunks = _enforce_max_size(chunks, size, overlap)
    return [c for c in chunks if len(c.strip()) >= MIN_CHUNK_CHARS]


def _split(text: str, separators: list[str], size: int, overlap: int) -> list[str]:
    sep = separators[0]
    rest = separators[1:]
    parts = text.split(sep)
    chunks: list[str] = []
    current = ""

    for part in parts:
        joined = current + sep + part if current else part

        if len(joined) <= size:
            current = joined
            continue

        if current.strip():
            if len(current) > size and rest:
                chunks.extend(_split(current, rest, size, overlap))
            else:
                chunks.append(current.strip())

        tail = _trailing_overlap(current, sep, overlap)
        current = tail + sep + part if tail else part

    if current.strip():
        if len(current) > size and rest:
            chunks.extend(_split(current, rest, size, overlap))
        else:
            chunks.append(current.strip())

    return chunks


def _trailing_overlap(text: str, sep: str, overlap_size: int) -> str:
    """Return the last ``overlap_size`` chars, trimmed to start at a separator boundary."""
    if not text or overlap_size <= 0:
        return ""
    tail = text[-overlap_size:]
    boundary = tail.find(sep)
    if boundary > 0:
        return tail[boundary + len(sep) :].strip()
    return tail.strip()


def _enforce_max_size(chunks: list[str], size: int, overlap: int) -> list[str]:
    """Hard-split any chunk that is still longer than ``size`` (a token with no separator)."""
    result: list[str] = []
    step = max(1, size - overlap)
    for chunk in chunks:
        if len(chunk) <= size:
            result.append(chunk)
            continue
        for start in range(0, len(chunk), step):
            piece = chunk[start : start + size]
            result.append(piece)
            if start + size >= len(chunk):
                break
    return result
