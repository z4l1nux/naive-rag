"""Recursive character text splitter — the "chunking" step of the pipeline."""

from __future__ import annotations

import re

# Separators tried in order — from coarsest to finest grain.
_SEPARATORS = ["\n\n", "\n", ". ", " "]

# A piece shorter than this (a heading, a page number, "Dr") means little on its own, so it is
# glued to the text that follows it instead of becoming a chunk of its own.
MIN_CHUNK_CHARS = 10

_WHITESPACE = re.compile(r"\s+")


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """
    Split ``text`` into chunks of at most ``size`` characters.

    Consecutive chunks share up to ``overlap`` characters of context.  The splitter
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

    return _drop_repeated_openings(_split(normalized, _SEPARATORS, size, overlap), overlap)


def _split(text: str, separators: list[str], size: int, overlap: int, prev: str = "") -> list[str]:
    """
    Pack the pieces of ``text`` (cut at ``separators[0]``) into chunks of at most ``size``.

    ``prev`` is the chunk that sits right before ``text`` in the document: its tail opens the
    first chunk built here, so neighbouring chunks share some context.  A chunk is only ever
    closed when it holds new text, so an overlap on its own is never emitted as a chunk.
    """
    sep, rest = separators[0], separators[1:]
    parts = [p for p in text.split(sep) if p.strip()]
    if rest:  # at the word level every piece is short, so there is nothing to glue
        parts = _glue_short_parts(parts, sep)

    chunks: list[str] = []
    seed = ""  # overlap text that opens the chunk being built
    body = ""  # new text of the chunk being built; non-empty while a chunk is open

    for part in parts:
        if body:
            joined = _join(body, part, sep)
            if len(_join(seed, joined, sep)) <= size:
                body = joined
                continue
            prev = _join(seed, body, sep).strip()
            chunks.append(prev)
            body = ""

        if len(part) > size:  # too big for any chunk: go one level finer, or cut it blindly
            if rest:
                pieces = _split(part, rest, size, overlap, prev)
            else:
                pieces = _hard_split(part, size, overlap)
            chunks.extend(pieces)
            prev = pieces[-1]
            continue

        # Start a new chunk. The overlap is trimmed so that it still leaves room for the part.
        seed = _overlap_tail(prev, min(overlap, size - len(part) - len(sep)))
        body = part

    if body:
        chunks.append(_join(seed, body, sep).strip())
    return chunks


def _glue_short_parts(parts: list[str], sep: str) -> list[str]:
    """
    Merge parts shorter than ``MIN_CHUNK_CHARS`` into their neighbour.

    A short part is usually a heading ("Setup"), a page number or an abbreviation ("Dr").
    Alone it would be an empty-looking chunk; glued to the text that follows it, it is context.
    A short part at the very end joins the part before it.  The result may be longer than the
    chunk size: the caller then splits it again at a finer separator.
    """
    glued: list[str] = []
    pending = ""
    for part in parts:
        part = _join(pending, part, sep)
        pending = ""
        if len(part.strip()) < MIN_CHUNK_CHARS:
            pending = part
        else:
            glued.append(part)
    if pending:
        if glued:
            glued[-1] = _join(glued[-1], pending, sep)
        else:
            glued.append(pending)
    return glued


def _join(left: str, right: str, sep: str) -> str:
    return f"{left}{sep}{right}" if left and right else left or right


def _overlap_tail(prev: str, limit: int) -> str:
    """The last ``limit`` characters of ``prev``, trimmed so that they start at a word boundary."""
    if limit <= 0 or not prev:
        return ""
    if len(prev) <= limit:
        return prev
    window = prev[-(limit + 1) :]  # one extra character tells whether the tail starts on a word
    boundary = _WHITESPACE.search(window)
    if boundary is None:  # a single token longer than the budget: cut it where the budget ends
        return prev[-limit:]
    return window[boundary.end() :]


def _hard_split(token: str, size: int, overlap: int) -> list[str]:
    """Cut a run of text that has no separator (a URL, a base64 blob) every ``size`` characters."""
    step = max(1, size - overlap)
    pieces: list[str] = []
    for start in range(0, len(token), step):
        pieces.append(token[start : start + size])
        if start + size >= len(token):
            break
    return pieces


def _drop_repeated_openings(chunks: list[str], overlap: int) -> list[str]:
    """
    Drop a chunk that the next chunk repeats, whole, as its opening.

    That happens to a chunk shorter than the overlap (a heading, a one-line paragraph) sitting
    in front of a long paragraph: the overlap carried into the next chunk is the whole of it.
    Nothing is lost by dropping it, and a chunk of a few words is noise in a search.
    """
    kept: list[str] = []
    for i, chunk in enumerate(chunks):
        after = chunks[i + 1] if i + 1 < len(chunks) else ""
        if len(chunk) <= overlap and len(after) > len(chunk) and after.startswith(chunk):
            continue
        kept.append(chunk)
    return kept
