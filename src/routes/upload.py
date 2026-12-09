import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from fastapi import APIRouter, Form, HTTPException, UploadFile

from .. import config, db
from ..chunker import chunk_text
from ..embeddings import embed_documents
from ..parsers import ParseError, extract_text, validate_file
from ..textutil import clean_text

log = logging.getLogger(__name__)
router = APIRouter()

MAX_FILENAME_CHARS = 255
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

# Parsing and chunking are CPU-bound and can take seconds on a big PDF.  They get a small pool
# of their own: a burst of uploads then queues here instead of using up the threads that the
# database calls and the health check run on.
_PARSE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="parse")


def safe_filename(name: str) -> str:
    """
    Keep only the final path component, without control characters (<= 255 chars).

    A name that is too long loses the end of its stem, never its extension: the extension
    decides how the file is parsed.
    """
    base = PurePosixPath(name.replace("\\", "/")).name
    base = _CONTROL_CHARS.sub("", clean_text(base)).strip()
    if len(base) > MAX_FILENAME_CHARS:
        stem, dot, ext = base.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            base = stem[: MAX_FILENAME_CHARS - len(ext) - 1].rstrip() + dot + ext
        else:
            base = base[:MAX_FILENAME_CHARS]
    return base


class _TooManyChunks(Exception):
    """The file cannot fit in ``MAX_CHUNKS_PER_FILE`` chunks of the requested size."""


def _extract_and_chunk(data: bytes, filename: str, size: int, overlap: int) -> list[str]:
    """Runs in ``_PARSE_POOL``: file bytes in, chunks out."""
    text = extract_text(data, filename)
    # Every chunk holds at most `size` characters, so this many characters can never fit in
    # MAX_CHUNKS_PER_FILE chunks: say no before spending time splitting them.
    if len(text) > config.MAX_CHUNKS_PER_FILE * size:
        raise _TooManyChunks(
            f"The file holds more text than {config.MAX_CHUNKS_PER_FILE} chunks of {size} "
            "characters can hold. Use a larger chunk size or split the file."
        )
    return chunk_text(text, size=size, overlap=overlap)


@router.post("")
async def upload(
    file: UploadFile,
    chunkSize: int = Form(default=1000, ge=100, le=8000),
    overlap: int = Form(default=150, ge=0, le=4000),
):
    """
    Import a file: extract text -> chunk -> embed -> store.

    Re-importing a file with the same name replaces its previous chunks.
    """
    filename = safe_filename(file.filename or "")
    if not filename:
        raise HTTPException(status_code=400, detail="No file was sent.")

    try:
        validate_file(filename)
    except ValueError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    if overlap > chunkSize // 2:
        raise HTTPException(status_code=422, detail="overlap must be at most half of chunkSize.")

    # Read one byte past the limit: enough to know it is too big without loading all of it.
    data = await file.read(config.MAX_FILE_SIZE + 1)
    if len(data) > config.MAX_FILE_SIZE:
        limit_mb = config.MAX_FILE_SIZE // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"The file exceeds the {limit_mb} MB limit.")

    loop = asyncio.get_running_loop()
    try:
        chunks = await loop.run_in_executor(
            _PARSE_POOL, _extract_and_chunk, data, filename, chunkSize, overlap
        )
    except ParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except _TooManyChunks as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc

    if not chunks:
        raise HTTPException(
            status_code=422,
            detail="No text found in the file (a scanned PDF needs OCR, which is not supported).",
        )
    if len(chunks) > config.MAX_CHUNKS_PER_FILE:
        raise HTTPException(
            status_code=413,
            detail=(
                f"The file produces {len(chunks)} chunks (limit {config.MAX_CHUNKS_PER_FILE}). "
                "Use a larger chunk size or split the file."
            ),
        )

    # Embed everything first, write second: if Ollama fails half-way, nothing changes.
    vectors = await embed_documents(chunks)
    count = await db.replace_file_chunks(filename, list(zip(chunks, vectors, strict=True)))
    return {"source": filename, "chunks": count}
