import asyncio
import logging
import re
from pathlib import PurePosixPath

from fastapi import APIRouter, Form, HTTPException, UploadFile

from .. import config, db
from ..chunker import chunk_text
from ..embeddings import embed_documents
from ..parsers import ParseError, extract_text, validate_file

log = logging.getLogger(__name__)
router = APIRouter()

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def safe_filename(name: str) -> str:
    """Keep only the final path component, without control characters (<= 255 chars)."""
    base = PurePosixPath(name.replace("\\", "/")).name
    return _CONTROL_CHARS.sub("", base).strip()[:255]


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

    try:
        text = await asyncio.to_thread(extract_text, data, filename)
    except ParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    chunks = chunk_text(text, size=chunkSize, overlap=overlap)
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
