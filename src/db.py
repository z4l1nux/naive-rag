"""
PostgreSQL + pgvector access.

The public functions are ``async`` and safe to ``await`` from request handlers.  Inside,
they use psycopg 3's *synchronous* connection pool and run in a worker thread
(``asyncio.to_thread``), so a slow query never blocks the event loop.

Why not psycopg's native async mode?  It cannot run on the ``ProactorEventLoop`` that is
asyncio's default on Windows, which would break ``uvicorn src.main:app`` for anyone
developing on Windows.  Threads work on every platform and every event loop.

Other design points:

* **No string-built SQL.**  The only part of a statement that cannot be a bind parameter is
  the column type (``vector(768)``); it is composed with ``psycopg.sql`` from a validated
  integer, never from user input.
* **One transaction per operation.**  ``get_db()`` commits on success and rolls back on any
  exception, so a failed upload can never leave half a file indexed.
* **The schema is checked on startup.**  If the table was created for a different embedding
  size, the app stops with an actionable message instead of failing on the first insert.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

log = logging.getLogger(__name__)

# pgvector's HNSW index supports up to 2000 dimensions for `vector` and up to 4000 for
# `halfvec` (half precision).  Larger embedding models therefore switch to `halfvec`.
HNSW_MAX_VECTOR_DIMS = 2000
HNSW_MAX_HALFVEC_DIMS = 4000
_MIN_EF_SEARCH = 40  # pgvector's own default

_pool: ConnectionPool | None = None
_stmts: Statements | None = None


class SchemaMismatch(RuntimeError):
    """The existing ``documents`` table does not match ``EMBEDDING_DIM``."""


def _in_thread[**P, R](fn: Callable[P, R]):
    """Expose a blocking function as a coroutine that runs it in a worker thread."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        return await asyncio.to_thread(fn, *args, **kwargs)

    return wrapper


# ── SQL statements ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Statements:
    """Every statement that depends on the embedding dimension, built once."""

    column_type: str  # e.g. "vector(768)"
    create_table: sql.Composable
    create_index: sql.Composable
    insert: sql.Composable
    insert_bulk: sql.Composable
    find_similar: sql.Composable


def build_statements(dim: int) -> Statements:
    if not 1 <= dim <= HNSW_MAX_HALFVEC_DIMS:
        raise ValueError(f"EMBEDDING_DIM must be between 1 and {HNSW_MAX_HALFVEC_DIMS}, got {dim}")

    if dim > HNSW_MAX_VECTOR_DIMS:
        type_name, ops_class = "halfvec", "halfvec_cosine_ops"
    else:
        type_name, ops_class = "vector", "vector_cosine_ops"

    column = sql.SQL("{}({})").format(sql.SQL(type_name), sql.Literal(dim))
    cast = sql.SQL(type_name)

    return Statements(
        column_type=f"{type_name}({dim})",
        create_table=sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id          SERIAL PRIMARY KEY,
                content     TEXT NOT NULL,
                embedding   {column},
                source_file TEXT,
                chunk_index INTEGER,
                created_at  TIMESTAMPTZ DEFAULT NOW()
            )
            """
        ).format(column=column),
        create_index=sql.SQL(
            "CREATE INDEX IF NOT EXISTS documents_embedding_hnsw_idx "
            "ON documents USING hnsw (embedding {ops})"
        ).format(ops=sql.SQL(ops_class)),
        insert=sql.SQL(
            "INSERT INTO documents (content, embedding, source_file, chunk_index) "
            "VALUES (%s, %s::{cast}, %s, %s) "
            "RETURNING id, content, source_file, chunk_index, created_at"
        ).format(cast=cast),
        insert_bulk=sql.SQL(
            "INSERT INTO documents (content, embedding, source_file, chunk_index) "
            "VALUES (%s, %s::{cast}, %s, %s)"
        ).format(cast=cast),
        find_similar=sql.SQL(
            """
            SELECT id, content, source_file,
                   ROUND((1 - (embedding <=> %(emb)s::{cast}))::numeric, 4) AS similarity
            FROM documents
            ORDER BY embedding <=> %(emb)s::{cast}
            LIMIT %(k)s
            """
        ).format(cast=cast),
    )


def _statements() -> Statements:
    if _stmts is None:
        raise RuntimeError("Database not initialised — call init_db() first")
    return _stmts


# ── Lifecycle ────────────────────────────────────────────────────────────────


# Arbitrary constant ("naiv"): every process that sets up the schema takes this advisory
# lock first.  Without it, several workers or replicas starting at once on a fresh database
# race each other, and one of them dies with a UniqueViolation (CREATE EXTENSION IF NOT
# EXISTS is not safe to run concurrently).
_SCHEMA_LOCK_KEY = 0x6E616976
_FILE_LOCK_CLASS = 0x66696C65  # namespace for the per-file locks ("file")


def _ensure_schema(dsn: str, stmts: Statements) -> None:
    """Create the extension, table and indexes if needed.  Safe to run concurrently."""
    # One transaction: the lock is released at commit/rollback, and a failed check (such as
    # a dimension mismatch) leaves nothing half-applied.
    with psycopg.connect(dsn, autocommit=True) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_KEY,))
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(stmts.create_table)
        # Non-destructive migration for tables created before file-upload support.
        conn.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_file TEXT")
        conn.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS chunk_index INTEGER")
        _check_dimension(conn, stmts)
        conn.execute(stmts.create_index)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS documents_source_file_idx ON documents (source_file)"
        )


def _init_sync(dsn: str, dim: int) -> None:
    global _pool, _stmts

    stmts = build_statements(dim)
    _close_sync()
    _ensure_schema(dsn, stmts)

    pool = ConnectionPool(
        dsn, min_size=1, max_size=10, open=False, kwargs={"row_factory": dict_row}
    )
    pool.open(wait=True, timeout=30)
    _pool, _stmts = pool, stmts


def _check_dimension(conn: psycopg.Connection, stmts: Statements) -> None:
    row = conn.execute(
        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'documents'::regclass AND attname = 'embedding'"
    ).fetchone()
    existing = row[0] if row else None
    if existing != stmts.column_type:
        raise SchemaMismatch(
            f"The documents table stores embeddings as {existing}, but "
            f"EMBEDDING_DIM={config.EMBEDDING_DIM} needs {stmts.column_type}. Either set "
            "EMBEDDING_DIM to match the table, or start from an empty database "
            "(docker compose down -v) and re-import your documents."
        )


def _close_sync() -> None:
    global _pool, _stmts
    pool, _pool, _stmts = _pool, None, None
    if pool is not None:
        pool.close()


async def init_db(dsn: str | None = None, dim: int | None = None) -> None:
    """Create the extension, table and indexes if needed, then open the connection pool."""
    dsn = dsn or config.DATABASE_URL
    if not dsn:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env or export it.")
    await asyncio.to_thread(_init_sync, dsn, dim or config.EMBEDDING_DIM)


close_db = _in_thread(_close_sync)


@contextmanager
def get_db(timeout: float | None = None) -> Iterator[psycopg.Connection]:
    """
    Borrow a pooled connection; commit on success, roll back on error.  Blocking.

    ``timeout`` is how long to wait for a free connection; the pool's own default (30 s) if omitted.
    """
    if _pool is None:
        raise RuntimeError("Database not initialised — call init_db() first")
    with _pool.connection(timeout=timeout) as conn:
        yield conn


# How long the health check waits for a pooled connection.  If PostgreSQL disappears while the app
# runs, the pool empties and cannot refill, and the default wait would make /api/health hang for
# 30 s (measured) although a container healthcheck only allows a few seconds.
PING_TIMEOUT_SECONDS = 3.0


@_in_thread
def ping() -> bool:
    """Is PostgreSQL answering?  Gives up after ``PING_TIMEOUT_SECONDS`` instead of hanging."""
    try:
        with get_db(timeout=PING_TIMEOUT_SECONDS) as conn:
            conn.execute("SELECT 1")
    except Exception:
        return False
    return True


# ── Helpers ──────────────────────────────────────────────────────────────────


def _file_lock_key(source_file: str) -> int:
    """A signed 32-bit key for ``pg_advisory_xact_lock``.  Two names sharing one only wait."""
    crc = zlib.crc32(source_file.encode("utf-8", "replace"))
    return crc - (1 << 32) if crc >= 1 << 31 else crc


def _vec(embedding: Sequence[float]) -> str:
    """Format a float sequence as a pgvector literal: ``[1.1,2.2,...]``."""
    return "[" + ",".join(repr(float(x)) for x in embedding) + "]"


# ── Queries (each one a single transaction) ──────────────────────────────────


@_in_thread
def insert_document(
    content: str,
    embedding: Sequence[float],
    source_file: str | None = None,
    chunk_index: int | None = None,
) -> dict:
    with get_db() as conn:
        cur = conn.execute(
            _statements().insert, (content, _vec(embedding), source_file, chunk_index)
        )
        return cur.fetchone()


@_in_thread
def replace_file_chunks(source_file: str, chunks: Sequence[tuple[str, Sequence[float]]]) -> int:
    """
    Atomically replace every chunk of ``source_file`` with ``chunks``.

    Re-uploading a file therefore updates it instead of duplicating it, and a failure
    half-way through leaves the previous version untouched.  Two uploads of the same file at
    the same moment take turns (a per-file advisory lock): without it each one's DELETE would
    miss the rows the other is inserting, and the file would end up stored twice.
    """
    with get_db() as conn:
        conn.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)", (_FILE_LOCK_CLASS, _file_lock_key(source_file))
        )
        conn.execute("DELETE FROM documents WHERE source_file = %s", (source_file,))
        with conn.cursor() as cur:
            cur.executemany(
                _statements().insert_bulk,
                [(text, _vec(emb), source_file, i) for i, (text, emb) in enumerate(chunks)],
            )
    return len(chunks)


@_in_thread
def list_documents() -> list[dict]:
    """Free-text documents (the ones that did not come from an uploaded file)."""
    with get_db() as conn:
        return conn.execute(
            "SELECT id, content, source_file, chunk_index, created_at "
            "FROM documents WHERE source_file IS NULL ORDER BY created_at DESC"
        ).fetchall()


@_in_thread
def list_files() -> list[dict]:
    with get_db() as conn:
        return conn.execute(
            "SELECT source_file, COUNT(*)::int AS chunk_count, MAX(created_at) AS created_at "
            "FROM documents WHERE source_file IS NOT NULL "
            "GROUP BY source_file ORDER BY MAX(created_at) DESC"
        ).fetchall()


@_in_thread
def delete_document(doc_id: int) -> bool:
    """Delete one free-text document.  A chunk of an imported file goes with its file instead."""
    with get_db() as conn:
        deleted = conn.execute(
            "DELETE FROM documents WHERE id = %s AND source_file IS NULL", (doc_id,)
        )
        return deleted.rowcount > 0


@_in_thread
def delete_file(source_file: str) -> int:
    with get_db() as conn:
        return conn.execute("DELETE FROM documents WHERE source_file = %s", (source_file,)).rowcount


@_in_thread
def find_similar(embedding: Sequence[float], top_k: int) -> list[dict]:
    """The ``top_k`` chunks closest to ``embedding`` by cosine distance (HNSW index)."""
    with get_db() as conn:
        # An HNSW scan returns at most `hnsw.ef_search` rows (40 by default), however large the
        # LIMIT: a wide reranking pool would silently come back short.  Transaction-local.
        conn.execute(
            "SELECT set_config('hnsw.ef_search', %s, true)", (str(max(top_k, _MIN_EF_SEARCH)),)
        )
        return conn.execute(
            _statements().find_similar, {"emb": _vec(embedding), "k": top_k}
        ).fetchall()
