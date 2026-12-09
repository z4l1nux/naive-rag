"""
Embeddings via Ollama.

Uses the batch ``/api/embed`` endpoint (a list in, a list out) instead of the older
single-text ``/api/embeddings`` one — importing a file is one round-trip per
``EMBED_BATCH_SIZE`` chunks rather than one per chunk.

Queries and documents are embedded through separate functions because some models
(EmbeddingGemma, nomic-embed-text, ...) are trained with different task prefixes for
each side; see ``EMBED_QUERY_PREFIX`` / ``EMBED_DOCUMENT_PREFIX`` in ``config.py``.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import httpx
from ollama import AsyncClient, ResponseError

from . import config
from .errors import BackendError, BackendUnavailable
from .textutil import redact_url


def make_client(**kwargs) -> AsyncClient:
    """
    An Ollama client for ``OLLAMA_HOST``.

    Without a timeout a hung Ollama would hold the request (and, for an upload, its memory)
    forever.  Extra keyword arguments go to the underlying ``httpx`` client; the tests use them
    to plug in an in-process fake.
    """
    timeout = httpx.Timeout(config.BACKEND_TIMEOUT_SECONDS, connect=5.0)
    return AsyncClient(host=config.OLLAMA_HOST, timeout=timeout, **kwargs)


# Shared with the chat call in rag.py.  Tests replace this attribute (see tests/conftest.py).
client = make_client()


def unavailable_message() -> str:
    return (
        f"Cannot reach Ollama at {redact_url(config.OLLAMA_HOST)}. Is it running? "
        "Start it with `ollama serve`."
    )


@contextmanager
def ollama_errors() -> Iterator[None]:
    """Turn what the Ollama client raises on network trouble into the app's own errors."""
    try:
        yield
    except (ConnectionError, httpx.ConnectTimeout) as exc:
        raise BackendUnavailable(unavailable_message()) from exc
    except httpx.TimeoutException as exc:
        raise BackendError(
            f"Ollama did not answer within {config.BACKEND_TIMEOUT_SECONDS} s. A large model can "
            "take a while to load: try again, or raise BACKEND_TIMEOUT_SECONDS."
        ) from exc
    except httpx.HTTPError as exc:  # connection dropped half-way, malformed reply...
        raise BackendError(f"The connection to Ollama failed ({type(exc).__name__}).") from exc


async def _embed(texts: list[str]) -> list[list[float]]:
    try:
        with ollama_errors():
            response = await client.embed(model=config.EMBED_MODEL, input=texts)
    except ResponseError as exc:
        raise BackendError(
            f"Ollama could not embed with '{config.EMBED_MODEL}': {exc.error}. "
            f"If the model is missing, run `ollama pull {config.EMBED_MODEL}`."
        ) from exc

    vectors = [list(v) for v in response.embeddings]
    if len(vectors) != len(texts):
        raise BackendError(f"Ollama returned {len(vectors)} embeddings for {len(texts)} inputs.")
    for vector in vectors:
        if len(vector) != config.EMBEDDING_DIM:
            raise BackendError(
                f"'{config.EMBED_MODEL}' returns {len(vector)}-dimensional vectors but "
                f"EMBEDDING_DIM={config.EMBEDDING_DIM}. Fix EMBEDDING_DIM (and recreate the "
                "database if it already holds data)."
            )
    return vectors


async def embed_query(text: str) -> list[float]:
    """Embed a user question."""
    (vector,) = await _embed([config.EMBED_QUERY_PREFIX + text])
    return vector


async def embed_documents(texts: Sequence[str]) -> list[list[float]]:
    """Embed document chunks, ``EMBED_BATCH_SIZE`` at a time, preserving order."""
    prefixed = [config.EMBED_DOCUMENT_PREFIX + t for t in texts]
    vectors: list[list[float]] = []
    for start in range(0, len(prefixed), config.EMBED_BATCH_SIZE):
        vectors.extend(await _embed(prefixed[start : start + config.EMBED_BATCH_SIZE]))
    return vectors
