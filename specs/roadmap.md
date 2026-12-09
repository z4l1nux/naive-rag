# Roadmap

## Phase 1: Core RAG ✅

A minimal working pipeline: question → embedding → vector search → generation.

- ✅ Educational script (`rag.py` in the repository root) with in-memory embeddings
- ✅ Step-by-step notebook (`rag.ipynb`)
- ✅ Chunking with a recursive character splitter (`src/chunker.py`)
- ✅ Async Ollama client for embeddings (`src/embeddings.py`)
- ✅ PostgreSQL + pgvector with an HNSW index (`src/db.py`)
- ✅ RAG pipeline with SSE streaming (`src/rag.py`)
- ✅ FastAPI app (`src/main.py`) with the `/api/query` endpoint (`src/routes/query.py`)
- ✅ Vanilla HTML/CSS/JS frontend (`public/`)
- ✅ Docker Compose (API + PostgreSQL)

## Phase 2: File ingestion ✅

Upload of real documents, with control over chunking.

- ✅ Parsers for PDF, DOCX, MD and TXT (`src/parsers.py`)
- ✅ `POST /api/upload` endpoint with configurable `chunkSize` and `overlap`
- ✅ CRUD for free-text documents (`POST/GET/DELETE /api/documents`)
- ✅ File management by `source_file` (`GET/DELETE /api/documents/files`)
- ✅ Automatic schema migration (`ALTER TABLE ADD COLUMN IF NOT EXISTS`)

## Phase 3: Alternative backends and KV-cache experiments ✅

Support for llama.cpp, whose KV-cache quantization is real but is set when the server starts, and a first set of KV-cache experiments.

- ✅ Backend abstraction (`src/backend.py`): Ollama | llama.cpp
- ✅ Async HTTP client for llama.cpp through `httpx` (`src/rag.py`)
- ✅ "TurboQuant": state, metrics and a KV memory formula (`src/turboquant.py`)
  - ✅ "Standard" mode, documented at the time as 8-bit with ~50% less memory
  - ✅ "Aggressive" mode, documented at the time as 3-bit TQ with ~73% less memory
- ✅ Configuration and metrics API (`/api/turboquant/*`)
- ✅ Backend switching API (`/api/backend/config`)

> Reworked in Phase 6. The two modes above only changed `num_ctx` and `num_batch` on Ollama requests. Nothing was quantized, so the percentages were wrong. They are now request-tuning profiles inside an honest KV-cache lab. The `/api/turboquant/*` paths and `src/turboquant.py` keep their names.

## Phase 4: Retrieval quality ✅

Better answers through a second, reranking step.

- ✅ **Post-retrieval reranking**: `cross-encoder/ms-marco-MiniLM-L-6-v2` through `sentence-transformers`, applied between `find_similar()` and prompt assembly (`src/reranker.py`)
- ✅ Reranker configuration endpoint (`GET/POST /api/reranker/config`, validating `top_n > top_k`)
- ✅ Comparative metrics: latency, `rank_changes` and `avg_rank_improvement` (`GET /api/reranker/metrics`)
- ✅ SSE event `{"type": "reranker"}` emitted after `sources` when reranking is active
- ✅ Reranker panel in the frontend: toggle, configurable top-N/top-K, latency/candidates/improvement cards, ↑/↓/= badges per source
- ✅ Improved system prompt: lets the model infer an answer when the context describes something indirectly
- ✅ TurboQuant "Aggressive" mode fixed: removed `num_keep=5`, which needlessly truncated prompts

## Phase 5: Security hardening (prioritized backlog)

Findings from the 2026-04-21 audit, ordered by severity. The HIGH and MEDIUM items were completed in Phase 6.

### HIGH

- ✅ **Server-side cap on `topK`**: `POST /api/query` accepted any `topK` from the client (LLM10, unbounded context). Done: `topK` must now be between 1 and 20 (`MAX_TOP_K`, enforced by the request model in `src/routes/query.py`); other values are rejected with a 422
- ✅ **Cap on the reranker's `top_n`**: `POST /api/reranker/config` had no maximum. Done: `top_n` must be between 2 and 50 (`MAX_RERANK_TOP_N`) and greater than `top_k`, which is itself limited to 20; violations are rejected with a 422 (`src/routes/settings.py`)

### MEDIUM

- ✅ **Structural separation in the prompt**: the retrieved context was concatenated directly with the user's question (LLM01). Done: the context is fenced in `<context>...</context>` tags, every spelling of a `<context>` tag inside a chunk is escaped (its `<` becomes `&lt;`; the first version deleted the tag, which a crafted chunk could reassemble, see Phase 6) so a chunk cannot close the block early, and the system prompt tells the model to treat that block as reference material, not instructions (`src/rag.py`). This is a mitigation, not a guarantee
- ✅ **No `query` field in the metrics**: `GET /api/reranker/metrics` exposed the content of users' questions. Done: `_record_metric()` in `src/reranker.py` no longer stores the question, and a test guards that

### LOW / INFORMATIONAL

- [ ] **Basic rate limiting**: no limit on requests per IP. Consider `slowapi` (FastAPI middleware) to limit queries to N per minute
- [ ] **Basic authentication**: all endpoints are public. Consider an API key in an `X-API-Key` header for non-local environments

## Phase 6: Audit and hardening (v0.3.0) ✅

A full audit of the code. Every finding was reproduced before it was fixed. It completed the HIGH and MEDIUM items of Phase 5 and made the project a solid starting point.

### Correctness

- ✅ **psycopg 3 instead of psycopg2**: a synchronous `ConnectionPool` called through `asyncio.to_thread` behind an async API (`src/db.py`). Psycopg's async mode cannot run on Windows' default event loop, and database, parsing and scoring work no longer blocks the event loop
- ✅ **Re-importing a file replaces its chunks** atomically (delete and insert in one transaction) instead of duplicating them
- ✅ **Batched embeddings** through Ollama `/api/embed` (`EMBED_BATCH_SIZE`), with optional query and document prefixes (`EMBED_QUERY_PREFIX`, `EMBED_DOCUMENT_PREFIX`)
- ✅ **Chunk overlap validated**: at most half of `chunkSize` (a larger overlap stored the same text two to four times)
- ✅ **Schema checked at start-up**: an `EMBEDDING_DIM` mismatch stops the app with instructions, and set-up runs under an advisory lock so workers starting together on an empty database do not race
- ✅ **Reranker model loads in the background** with a status you can poll (`GET /api/reranker/config`)
- ✅ **KV-cache lab instead of "TurboQuant"**: Profiles A and B are request tuning (`num_ctx`, `num_batch`); the memory figure is a formula over the cache type declared in `KV_CACHE_TYPE`, using the real ggml block sizes (Q8_0 saves 47%, Q4_0 72%); a what-if chart compares FP16, Q8_0, Q4_0 and the 3.5-bit rate reported in the TurboQuant paper. Nothing is quantized, and the project does not implement TurboQuant
- ✅ **UI shows the server's real error messages** (it read `data.error`, the API sends `detail`) and a banner that explains what is down: Ollama, a missing model or the database

### Security

- ✅ HIGH and MEDIUM items of Phase 5: `topK` and `top_n` limits, `<context>` fencing, no questions in the reranker metrics
- ✅ **Input limits** on every endpoint: question length, `topK`, `top_n`, document length, file size and chunks per file
- ✅ **Upload hardening**: extension allow-list, size cap applied while reading, decompression-bomb guard for DOCX, base-name-only filenames
- ✅ **All SQL composed with `psycopg.sql`**: no string-built SQL and no `nosemgrep` suppressions
- ✅ Unexpected errors are logged on the server and answered with a generic message instead of echoing exception text

### A second round: what an independent review found in the first

The first round of fixes was reviewed again from scratch. Each finding was reproduced, fixed with a regression test, and the test was checked to fail without the fix.

- ✅ **Prompt fence**: every spelling of a `<context>` tag is escaped instead of deleted (deleting let `</con</context>text>`, or a doubled bracket, reassemble a real tag), and the retrieved text is capped (`MAX_CONTEXT_CHARS`, narrower while a KV-lab profile shrinks the window) so the model's window cannot silently drop the rules at the start of the prompt
- ✅ **Request bodies** are refused while they arrive (with or without `Content-Length`) and then drained, so the client reads the 413 instead of a connection reset; NUL characters and lone surrogates are stripped; 422 responses no longer echo the rejected input
- ✅ **DOCX expansion** is bounded (unpacked size, XML tags, archive entries) by streaming the XML before the parser sees it, and parsing runs in its own small thread pool
- ✅ **Chunker**: the overlap is never stored as a chunk of its own, short headings stay with their text, and overlaps start on a word boundary
- ✅ **Concurrency**: re-imports of one file are serialised with an advisory lock; `hnsw.ef_search` follows the `LIMIT`, so a wide reranking pool is not cut short
- ✅ **Time limits**: Ollama and llama.cpp calls time out (`BACKEND_TIMEOUT_SECONDS`), and `/api/health` answers 503 in seconds when PostgreSQL disappears instead of waiting 30 s for a pooled connection
- ✅ **Consistency**: settings the UI can change are read once per question; `DELETE /api/documents/{id}` leaves the chunks of imported files alone; `user:password@` is hidden in backend URLs

### Structure and dependencies

- ✅ One configuration module (`src/config.py`), typed errors (`src/errors.py`), `GET /api/health`, and the settings routes split out into `src/routes/settings.py`
- ✅ `sentence-transformers` and `torch` moved to the optional `rerank` extra (CPU build of PyTorch on Linux). `groq` and the runtime `numpy` dependency dropped
- ✅ MIT license

### Tests, Docker and CI

- ✅ **Nearly 400 hermetic tests** (under 30 s): Ollama replaced by an in-process fake (`tests/fake_ollama.py`), throw-away databases, no PyTorch needed
- ✅ **Docker**: multi-stage image with a pinned uv, a non-root user and a healthcheck on `/api/health`. Compose adds a read-only root filesystem, dropped capabilities and ports published on `127.0.0.1` only. 2.09 GB with the reranker, 306 MB without (`WITH_RERANK=0`)
- ✅ **CI** (`.github/workflows/ci.yml`): ruff, pytest on Python 3.12 and 3.13 against a pgvector service, and a Docker build with a smoke test. It runs on `push` to `main` and on every pull request, so a commit with a pull request does not run twice. Every action in every workflow is pinned by commit SHA
- ✅ **Dependabot** for uv, GitHub Actions and Docker, with weekly updates (grouped for uv and GitHub Actions) and a 7-day cooldown, so a release published an hour ago is not proposed at once. The lock file was refreshed by hand under the same rule, and never downgraded

### Documentation

- ✅ All documentation in English, a rewritten README, a guide to using the project as a template (`docs/using-as-a-template.md`), a learning path (`docs/learning-path.md`), `CONTRIBUTING.md` and `SECURITY.md`

Still open: authentication, rate limiting and multi-tenancy (see the LOW items in Phase 5). Until they exist the project is not production-ready.

## Backlog (no defined priority)

- [ ] Automatic RAG-quality evaluation (faithfulness, answer relevancy, context recall), starting from a small evaluation set
- [ ] Additional parsers: Excel (`.xlsx`), HTML, images with OCR
- [ ] Hybrid search: vector + full-text (pgvector + `tsvector`)
- [ ] Metadata filters, for example restricting a query to some files (`find_similar` has no `WHERE` clause today)
- [ ] Pin the reranker model to a fixed revision (`RERANK_MODEL` is downloaded from Hugging Face with no pinned revision or checksum)
- [ ] Known rough edges, none of them dangerous: the chunker treats only `". "` as a sentence end (`?` and `!` are not) and a sentence cut at the size limit loses its period; `POST /api/reranker/config` resets fields you leave out to their defaults instead of keeping their value; the UI's KV-cache formula box is fixed at the default model shape; the UI forgets the KV history on reload; `/docs` and `/redoc` load their assets from a CDN; there is no `LLAMACPP_API_KEY` for a llama-server that needs one; `PORT` is read by Compose and the Dockerfile, not by the app
