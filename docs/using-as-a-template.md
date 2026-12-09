# Using naive-rag as a starting point

This repository is meant to be forked. It is small enough to read in an afternoon, it has no framework to learn first, and it ships the unglamorous parts (tests, Docker, CI, input limits) that most RAG demos leave out.

It is **not** production-ready as it stands: there is no authentication, no rate limiting and no multi-tenancy. [Section 4](#4-before-it-meets-real-users) lists what to add.

## 1. Make it yours

1. Fork or clone the repository. If you use *Use this template* on GitHub you start with a clean history.
2. Rename the project: `name`, `description`, `authors` and `[project.urls]` in `pyproject.toml`; `title` in `src/main.py`; the image labels in the `Dockerfile`; the README.
3. Keep `LICENSE` (MIT). The only requirement is that the copyright notice stays; add your own line under the original one.
4. Delete what you do not need. The pieces are independent on purpose:

| To drop | Remove |
|---|---|
| The KV-cache lab | `src/turboquant.py`, its routes in `src/routes/settings.py`, the `turboquant.*` calls in `rag_stream` (`src/rag.py`), `tests/test_turboquant.py`, the lab panel in `public/` |
| The reranker | `src/reranker.py`, its routes and the rerank step in `rag_stream`, the `rerank` extra in `pyproject.toml`, `WITH_RERANK` in the Dockerfile and Compose file, `tests/test_reranker.py`, its panel in `public/` |
| The llama.cpp backend | `src/backend.py`, `_stream_llamacpp` in `src/rag.py`, the backend route, its tests |
| The UI | `public/` (the API stands on its own; remove the static mount at the end of `src/main.py` too) |

Run `uv run pytest` after each removal. The suite tells you what you forgot.

## 2. Swap the models

- **Answer model:** set `TEXT_MODEL` and `ollama pull` it.
- **Embedding model:** set `EMBED_MODEL` and `EMBEDDING_DIM` together, and add `EMBED_QUERY_PREFIX` / `EMBED_DOCUMENT_PREFIX` if the model is trained with task prefixes. The vector column has a fixed size, so an existing database must be recreated (`docker compose down -v`) and its documents re-imported. The app refuses to start on a mismatch and tells you so. Up to 2000 dimensions use `vector`; 2001 to 4000 use `halfvec` automatically (the HNSW index limits).
- **A different inference server:** anything that speaks the OpenAI chat-completions protocol with streaming works through the *llama.cpp* path: set `LLAMACPP_HOST` and `LLAMACPP_MODEL`. It sends no `Authorization` header today, so a hosted API needs one added in `_stream_llamacpp`. Remember that this sends your retrieved text to a third party, which the local-first design avoids.
- **A different embedding provider:** replace `_embed` in `src/embeddings.py`. Everything else only calls `embed_query` and `embed_documents`.

## 3. Shape the data and the prompt

- **Schema.** The table is `documents(id, content, embedding, source_file, chunk_index, created_at)`, created in `_ensure_schema` in `src/db.py`. To add columns such as `tenant_id` or a `metadata JSONB`, add an `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` next to the existing ones (they are how earlier versions were migrated), then pass the new values through `insert_document` / `replace_file_chunks` and filter in `find_similar`. For anything beyond a couple of columns, adopt a migration tool such as Alembic.
- **Chunking.** `chunkSize` and `overlap` are parameters of the upload request; [chunking.md](chunking.md) explains how to pick them for your corpus.
- **The prompt.** `SYSTEM_PROMPT` and `build_messages` in `src/rag.py` are the whole prompt. Change the tone, the language policy or the citation format there; the tests in `tests/test_rag.py` show what is expected to stay (context fencing, language, empty knowledge base).
- **Retrieval.** `find_similar` is a single SQL query. Hybrid search (a `tsvector` column fused with the vector ranking) is a natural next step.

## 4. Before it meets real users

| Gap | What to do |
|---|---|
| **Authentication and authorisation** | None today. Add a FastAPI dependency (an API key checked with `secrets.compare_digest`, or OIDC) and attach it to the routers in `src/main.py` with `dependencies=[Depends(...)]`. Until then keep the ports on `127.0.0.1`, as Compose does by default. |
| **Rate limiting** | Add it at the reverse proxy, or with `slowapi`. A streamed answer holds a GPU slot for seconds. |
| **Multi-tenancy** | All documents share one namespace. Add a tenant column, filter on it in *every* query, and enforce per-tenant limits. |
| **TLS and CORS** | Terminate TLS at a reverse proxy. The UI is served from the same origin, so no CORS is configured. |
| **Shared state** | The reranker toggle, the backend choice and the KV profile live in memory, per process. With several workers they diverge and reset on restart; move them to the database or Redis. Schema set-up is already safe for concurrent workers (an advisory lock). |
| **Capacity** | The pool allows 10 connections (`max_size` in `src/db.py`), and blocking work runs on the default thread pool. Tune both for your load. |
| **Observability** | Add structured logs, metrics and tracing. `/api/health` is ready for container and load-balancer probes. |
| **Backups** | The data is the `pgdata` volume; schedule `pg_dump`. |
| **Quality evaluation** | There is no automatic measure of answer quality (faithfulness, answer relevance, context recall). Build a small evaluation set before you tune anything. |
| **Data governance** | Decide what may be indexed, who may see which chunk, and how long it is kept. |

## 5. Reusable engineering patterns

These are useful even if you throw the RAG away:

- **Testing an LLM app without an LLM.** `tests/fake_ollama.py` is an in-process fake of the Ollama API, injected through `httpx.ASGITransport`. It makes the whole pipeline testable in under 30 seconds, offline, in CI.
- **Throw-away databases per test session** (`tests/conftest.py`), so integration tests never touch real data.
- **One configuration module.** Every setting is read once in `src/config.py`, and a test fails if one is missing from `.env.example`.
- **Async API over a synchronous driver.** `src/db.py` runs a psycopg 3 sync pool through `asyncio.to_thread`. This works on every OS, including Windows, where psycopg's async mode cannot run on the default event loop.
- **A hardened container.** Multi-stage build, pinned uv, non-root user, read-only root filesystem, dropped capabilities, healthcheck, localhost-only ports.
- **CI that mirrors a real pipeline.** Lint, tests on two Python versions, Docker build and smoke test, SAST, secret scanning, SCA, SHA-pinned actions and Dependabot.
- **Supply-chain hygiene.** Actions pinned by commit SHA, `uv sync --frozen` in CI and in the Dockerfile, and Dependabot with a 7-day cooldown, so a release that was published an hour ago (and may be compromised) is not proposed at once. A hand refresh of `uv.lock` follows the same rule and never goes backwards; the commit message of the lock refresh spells out how.
- **Tests that are checked to fail.** Revert a fix and watch its test fail. Doing that to this suite found tests that passed either way, for example a test that could not tell *escaping* a `<context>` tag from *deleting* it, because only a doubled bracket exposes the difference.
