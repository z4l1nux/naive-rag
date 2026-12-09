# Changelog

## 2026-12-09

### 0.3.0: audit, hardening and English documentation

- fix(ui): show the server's real error messages (the UI read `data.error`, the API sends `detail`)
- fix: re-importing a file now replaces its chunks atomically instead of duplicating them
- fix: embed in batches through Ollama `/api/embed`; add optional query and document prefixes
- fix: reject a chunk overlap above half the chunk size (it stored the same text two to four times over)
- fix: check the schema at start-up and refuse to run on an `EMBEDDING_DIM` mismatch, with instructions
- fix: set the schema up under an advisory lock (workers starting together on an empty database crashed on `CREATE EXTENSION`)
- fix: load the reranker model in the background with a pollable status, and stop blocking the event loop with database, parsing and scoring work
- fix: stop keeping user questions in the reranker metrics
- fix: rework the "TurboQuant" panel into an honest KV cache lab: estimates from the declared cache type, real ggml block sizes, a what-if chart, and no claim that anything is quantized
- feat: `/api/health` and a UI banner that explains what is down (Ollama, a missing model, the database)
- feat: input limits on every endpoint, a zip-bomb guard, basename-only filenames, and `<context>` fencing against prompt injection
- refactor: psycopg2 to psycopg 3 (a sync pool behind `asyncio.to_thread`, so it works on Windows), one `config.py`, typed errors, settings routes split out
- fix(chunker): never store the overlap as a chunk of its own, keep short headings with their text instead of dropping them, and start overlaps on a word boundary
- fix: escape every spelling of a `<context>` tag in retrieved text (deleting the tag let `</con</context>text>` close up into a new one) and cap the retrieved text per prompt (`MAX_CONTEXT_CHARS`)
- fix: refuse an oversized request body while it arrives and drain it, so the client reads a 413 and not a connection reset; strip NUL characters and lone surrogates; stop echoing rejected input in 422 responses
- fix: bound DOCX expansion (unpacked size, XML tags, archive entries) before parsing, and parse in a dedicated two-thread pool
- fix: serialise re-uploads of one file with an advisory lock, and raise `hnsw.ef_search` to the query limit so a wide reranking pool is not cut short
- fix: time out Ollama and llama.cpp (`BACKEND_TIMEOUT_SECONDS`) and explain network failures; read the settings the UI can change once per question; record llama.cpp runs under profile `off`
- fix: `DELETE /api/documents/{id}` no longer removes a single chunk of an imported file, and `user:password@` is hidden in backend URLs
- fix: `/api/health` answers 503 in seconds when PostgreSQL disappears under a running app (it waited 30 s for a pooled connection)
- build: `sentence-transformers` and `torch` become the optional `rerank` extra, with the CPU build of PyTorch on Linux (about 2.3 GB less); drop `groq` and the runtime `numpy` dependency
- build(docker): multi-stage image, non-root user, read-only filesystem, healthcheck, ports on `127.0.0.1` (2.09 GB with the reranker, 306 MB without)
- test: nearly 400 hermetic tests (in-process fake Ollama, throw-away databases)
- ci: add `ci.yml` (ruff, tests on Python 3.12 and 3.13, Docker smoke test), pin every action by SHA, least-privilege permissions, Dependabot for uv, GitHub Actions and Docker
- docs: translate everything to English; rewrite the README; add a template guide, a learning path, CONTRIBUTING, SECURITY and an MIT license
- fix(ci): pin Semgrep's Python to 3.13 (3.15 crashed `semgrep-core`) and stop running Semgrep and vet twice per commit
- chore(deps): bump the uv group (2 updates)
- chore(deps): refresh `uv.lock` with releases at least a week old, never downgrading what `main` already had
- ci(dependabot): wait 7 days before proposing a new release

## 2026-12-08
- chore(deps): bump the uv group (11 updates)

## 2026-04-21

### Phase 4: reranking and quality improvements

- feat: add `src/reranker.py`, a `ms-marco-MiniLM-L-6-v2` cross-encoder with lazy loading, configurable top-N/top-K, and latency and rank_changes metrics
- feat: integrate the reranker into the RAG pipeline: fetch top-N candidates, rerank them through an async executor, emit a `{"type":"reranker"}` SSE event after `sources`
- feat: `GET/POST /api/reranker/config` and `GET /api/reranker/metrics` endpoints in `src/main.py`
- feat: Reranker panel in the frontend: enable/disable toggle, top-N/top-K inputs, latency/candidates/improvement cards, rank-delta badges on the sources
- fix: move `sentence-transformers` to the main dependencies in `pyproject.toml` (it was in the dev group and not installed in Docker)
- fix: remove `num_keep=5` from the TurboQuant Aggressive mode (`src/turboquant.py`); it truncated prompts for no real benefit on this workload
- fix: improve the system prompt in `src/rag.py` so the model may infer an answer when the context describes something indirectly

## 2026-04-15
- chore: change logic

## 2026-04-11
- fix: add llama.cpp
- feat: add turboQuant

## 2026-04-07
- fix: change example rag code

## 2026-04-04
- chore: implement chunk

## 2026-04-03
- fix: change mermaid
- fix: mermaid
- chore: improve diagram angles
- chore: add readme.md
- feat: implement a RAG from scratch in Python
