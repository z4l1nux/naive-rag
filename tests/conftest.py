"""
Shared fixtures.

* Unit tests need nothing but this repository.
* Integration tests (marked ``integration``) need a PostgreSQL with pgvector.
  ``docker compose up -d postgres`` is enough; point ``TEST_DATABASE_URL`` elsewhere if
  you like.  Each test session creates its own throw-away database and drops it at the
  end, so your real data is never touched.  Without a server those tests are *skipped*.
* Ollama is never needed: ``tests/fake_ollama.py`` stands in for it, in-process.
"""

from __future__ import annotations

import os
import uuid

# Make the suite hermetic: whatever a developer's .env says, tests run with these.
# (python-dotenv never overrides variables that are already set.)
os.environ.update(
    {
        "EMBEDDING_DIM": "768",
        "EMBED_MODEL": "embeddinggemma:latest",
        "TEXT_MODEL": "gemma4:latest",
        "OLLAMA_HOST": "http://fake-ollama",
        "LLAMACPP_HOST": "http://fake-llamacpp",
        "LLAMACPP_MODEL": "fake-model",
        "EMBED_QUERY_PREFIX": "",
        "EMBED_DOCUMENT_PREFIX": "",
        "EMBED_BATCH_SIZE": "32",
        "KV_CACHE_TYPE": "f16",
        "KV_HIDDEN_DIM": "2048",
        "KV_LAYERS": "48",
    }
)

import httpx  # noqa: E402
import psycopg  # noqa: E402
import pytest  # noqa: E402
from ollama import AsyncClient  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import make_conninfo  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from src import backend, config, db, embeddings, reranker, turboquant  # noqa: E402
from tests import fake_ollama  # noqa: E402

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgres://raguser:ragpass@127.0.0.1:5433/ragdb"
)


# ── Ollama ───────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def fake_ollama_client(monkeypatch):
    """Point the app's Ollama client at the in-process fake and record its traffic."""
    fake_ollama.calls.clear()
    client = AsyncClient(
        host=config.OLLAMA_HOST, transport=httpx.ASGITransport(app=fake_ollama.app)
    )
    monkeypatch.setattr(embeddings, "client", client)
    return fake_ollama


# ── Global in-memory state ───────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def reset_global_state():
    """turboquant / backend / reranker keep process-wide state: start every test clean."""
    turboquant._state.update(enabled=False, mode="off")
    turboquant._metrics.clear()
    backend._state["backend"] = "ollama"
    reranker._state.update(enabled=False, top_n=10, top_k=3)
    reranker._metrics.clear()


# ── PostgreSQL ───────────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def new_database():
    """Factory: create a throw-away database on the test server and return its DSN."""
    try:
        admin = psycopg.connect(TEST_DATABASE_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(
            f"PostgreSQL is not reachable ({type(exc).__name__}); "
            "start it with `docker compose up -d postgres` to run the integration tests."
        )

    created: list[str] = []

    def make() -> str:
        name = f"naive_rag_test_{uuid.uuid4().hex[:8]}"
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        created.append(name)
        return make_conninfo(TEST_DATABASE_URL, dbname=name)

    yield make

    for name in created:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
    admin.close()


@pytest.fixture(scope="session")
def test_dsn(new_database) -> str:
    return new_database()


@pytest.fixture
async def db_ready(test_dsn):
    """
    An initialised, empty ``documents`` table for the duration of one test.

    Yields a separate, plain psycopg connection (autocommit) that tests can use to look at
    the database *independently* of the code under test.
    """
    await db.init_db(test_dsn, 768)
    with psycopg.connect(test_dsn, autocommit=True, row_factory=dict_row) as inspector:
        inspector.execute("TRUNCATE documents RESTART IDENTITY")
        yield inspector
    await db.close_db()


# ── HTTP client for the real FastAPI app ─────────────────────────────────────


@pytest.fixture
async def client():
    """Talks to the real app in-process.  Pair with ``db_ready`` for routes that use the DB."""
    from src.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
