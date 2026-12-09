# Tech Stack

## Current stack

| Layer | Technology | Decision |
|-------|-----------|----------|
| Runtime | Python 3.12+ and `uv` | uv for fast dependency and environment management. CI runs Python 3.12 and 3.13 |
| API | FastAPI + uvicorn | Native async, `StreamingResponse` for SSE, Pydantic validation (the request limits live in the models). OpenAPI docs at `/docs` |
| Vector database | PostgreSQL 17 + pgvector (HNSW, cosine distance) | HNSW works well from the first document, with no training step. The column is `vector(N)` up to 2000 dimensions and `halfvec(N)` from 2001 to 4000. The schema is created and checked at start-up |
| Database driver | psycopg 3, synchronous `ConnectionPool` run in threads | `src/db.py` exposes an `async` API over `asyncio.to_thread`, so a slow query never blocks the event loop and it also works on Windows. All SQL is composed with `psycopg.sql` |
| Embeddings | Ollama (`embeddinggemma:latest`, 768 dimensions) | Always through Ollama, in batches through `/api/embed` (`EMBED_BATCH_SIZE`, default 32). Optional task prefixes (`EMBED_QUERY_PREFIX`, `EMBED_DOCUMENT_PREFIX`) for models trained with them |
| Text generation | Ollama (`gemma4:latest`) | Default backend, zero configuration |
| Text generation (alt) | llama.cpp / `llama-server` (GGUF), OpenAI-compatible `/v1/chat/completions` | Switchable at runtime from the UI (`/api/backend/config`). KV-cache quantization there is real, but it is set when the server starts |
| KV cache | KV-cache lab (`src/turboquant.py`): request-tuning profiles and a memory estimator | Nothing is quantized. Profiles A and B only set `num_ctx` and `num_batch` on Ollama requests, and the memory figure is a formula over the cache type you declare with `KV_CACHE_TYPE`. TurboQuant (Google, ICLR 2026) appears only as a what-if bar, not as an implementation |
| Containers | Docker Compose and a multi-stage Dockerfile | PostgreSQL and the API run in containers. Ollama and llama.cpp stay on the host and are reached through `host.docker.internal` (on Linux they must listen on an address the container can reach). Non-root user (uid 10001), read-only filesystem, ports published on `127.0.0.1`, healthcheck on `/api/health` |
| Parsers | `pypdf`, `python-docx` | PDF and DOCX; MD and TXT are read as plain UTF-8 |
| HTTP client | `httpx` (async) | Streaming from llama.cpp |
| Chunking | Recursive character splitter (own code) | No external dependencies; logic in `src/chunker.py` |
| Reranking | `sentence-transformers` (`cross-encoder/ms-marco-MiniLM-L-6-v2`), optional `rerank` extra | Local cross-encoder, switched on and off through the API. The model (~85 MB) downloads in the background the first time it is enabled. Install with `uv sync --extra rerank`; the Docker image includes it unless built with `WITH_RERANK=0` (2.09 GB with it, 306 MB without). When enabled, `top_n` candidates are fetched and the reranker's own `top_k` are kept; the request's `topK` applies only when reranking is off |
| Frontend | Vanilla HTML + CSS + JS | No framework and no build step |
| Configuration | `src/config.py` and `.env` | Settings are read in one module, with their defaults, and documented in `.env.example` (only `LOG_LEVEL` is read elsewhere, in `src/main.py`). Defaults use `127.0.0.1` rather than `localhost`: on Windows `localhost` is tried over IPv6 first and each new connection then waits about 2 s |
| Tests | `pytest`, `pytest-asyncio` and `ruff` | Nearly 400 hermetic tests (under 30 s). Ollama is replaced by an in-process fake (`tests/fake_ollama.py`); database tests create and drop throw-away databases and are skipped when no PostgreSQL is reachable. The suite passes with or without PyTorch |

## Notable design decisions

**Why psycopg 3's synchronous pool in threads, not an async driver?**
The public API of `src/db.py` is `async`, but inside it uses psycopg 3's synchronous `ConnectionPool` and runs each operation in a worker thread (`asyncio.to_thread`). psycopg's own async mode cannot run on the `ProactorEventLoop` that asyncio uses by default on Windows, so it would break `uvicorn src.main:app` for anyone developing there. Threads work on every platform and every event loop, and a slow query no longer blocks the event loop. Earlier versions called psycopg2 directly from `async def` handlers, which did block it. The cost is a thread per in-flight query; the pool (at most 10 connections) and the default thread pool bound the concurrency.

**Why SSE instead of WebSocket?**
SSE is unidirectional and enough for streaming text. It is simpler and works over plain HTTP.

**Why a conditional `halfvec`?**
pgvector's HNSW index supports up to 2000 dimensions for `vector` and up to 4000 for `halfvec`. `EMBEDDING_DIM` picks the type automatically: `vector` up to 2000, `halfvec` from 2001 to 4000, and anything outside 1 to 4000 is rejected at start-up. The existing table is checked too: if its column does not match `EMBEDDING_DIM`, the app refuses to start and says how to fix it (`docker compose down -v` and re-import). Schema set-up runs under a PostgreSQL advisory lock, so several workers or replicas starting on an empty database do not race.

**Why is reranking an optional extra?**
`sentence-transformers` brings PyTorch, a heavy dependency: the Docker image is 2.09 GB with it and 306 MB without. The app, the test suite and CI run without it. Enabling the reranker without the extra returns a 422 that says to run `uv sync --extra rerank`.

## Security (SDLC)

### Tools

| Layer | Tool | Trigger | Local command |
|-------|------|---------|---------------|
| SAST | Semgrep (`auto` ruleset, fails on ERROR severity) | push to `main` and every pull request | `uv tool run semgrep --config auto src/ --text` |
| SCA | safedep/vet in CI (policy in `.github/policies/vet-policy.yml`) | push to `main` and every pull request | `uv tool run --python 3.12 pip-audit --requirement <(uv export --no-hashes --no-dev)` (pip-audit, locally) |
| Secrets | TruffleHog (the commits of each push or pull request) | push to `main`/`master`, pull requests into `main`/`master`, manual run | workflow `trufflehog.yml` |

### Workflows in `.github/workflows/`

| File | Tool | Trigger |
|------|------|---------|
| `ci.yml` | ruff; pytest on Python 3.12 and 3.13 against a pgvector service, without PyTorch; Docker build and smoke test | `push` on `main`, `pull_request` on any branch |
| `cicd.semgrep-reusable.yml` | Semgrep SAST (Python pinned to 3.13) | `push` on `main`, `pull_request` on any branch |
| `vet-sca-reusable.yml` | safedep/vet (SCA) | `push` on `main`, `pull_request` on any branch |
| `trufflehog.yml` | TruffleHog (secrets) | `push` on `main`/`master`, `pull_request` into `main`/`master`, manual |

`push` runs only on `main`. A branch with a pull request is covered by the `pull_request` event, so the same commit is not built or scanned twice. Every action is pinned by commit SHA. Semgrep, TruffleHog and CI use a read-only token (vet needs write access to comment on pull requests and upload findings). `.github/dependabot.yml` keeps uv, GitHub Actions and Docker up to date with weekly updates (grouped for uv and GitHub Actions).

### Current posture

| Control | Status |
|---------|--------|
| Non-root container | ✅ `USER app` (uid 10001) in the Dockerfile |
| Container hardening | ✅ Compose sets `read_only: true`, a tmpfs `/tmp`, `cap_drop: [ALL]` and `no-new-privileges` |
| Network exposure | ✅ Ports are published on `127.0.0.1` only (`BIND_ADDRESS` changes that) |
| Input limits | ✅ Question length, `topK` (at most 20), rerank `top_n` (at most 50, greater than `top_k`), document length, file size and chunks per file |
| Upload hardening | ✅ Extension allow-list, size cap applied while reading, decompression-bomb guard for DOCX, filenames reduced to their base name |
| SQL injection | ✅ All SQL is composed with `psycopg.sql` and values are bound parameters; no `nosemgrep` suppressions are needed |
| Prompt injection (LLM01) | ⚠️ Mitigated, not solved: retrieved chunks are fenced in `<context>` tags (every spelling of a `<context>` tag inside a chunk is escaped, and the amount of retrieved text is capped) and the system prompt says they are data, not instructions. A model can still be talked into following instructions hidden in a document |
| Data exposure | ✅ The reranker metrics keep no user questions; unexpected errors are logged and answered with a generic message |
| CVEs in dependencies | ✅ safedep/vet runs in CI and its policy flags critical and high vulnerabilities; Dependabot opens weekly updates, only for releases at least 7 days old |
| Secrets in git history | ✅ TruffleHog scans the commits of every push and pull request |
| SAST | ✅ Semgrep runs on every push to `main` and every pull request, and fails on ERROR-severity findings |
| CI supply chain | ✅ Every action is pinned by commit SHA |
| Authentication | ⚠️ None: anyone who can reach the port can read, add and delete documents and use the model. Put an authenticating reverse proxy in front before exposing it |
| Rate limiting | ⚠️ None |
| Multi-tenancy | ⚠️ None: all documents share one namespace |

## Known gaps

| Gap | Impact | Status |
|-----|--------|--------|
| ~~Reranking~~ | Implemented in `src/reranker.py` | ✅ Phase 4 |
| Authentication and rate limiting | Anyone who can reach the port can read, add and delete documents and spend model time | Open (Phase 5, LOW) |
| RAG evaluation | No automatic quality metrics (faithfulness, relevancy, recall) | Backlog |
| Additional parsers | No support for Excel, HTML or images with OCR | Backlog |
| Hybrid search | No combination of vector search and full-text search (BM25/`tsvector`) | Backlog |
| Metadata filters | Every query searches all documents; there is no filtering by file | Backlog |
| Reranker model pinning | The model is downloaded from Hugging Face with no pinned revision or checksum | Backlog |
| Multi-collection | All documents share one vector namespace | Not planned |
| Shared runtime state | The reranker, backend and KV profile choices live in memory, per process: they reset on restart and differ between workers | Not planned |
