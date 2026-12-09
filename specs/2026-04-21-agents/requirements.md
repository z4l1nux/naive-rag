# Requirements: design decisions (retroactive)

> **Status:** a retroactive record of Phases 1 to 3, all implemented. Despite the directory name it does not cover agents: there is no agent code in `src/`. Later changes (v0.3.0, see `specs/roadmap.md`, Phase 6): psycopg 3 with a synchronous pool run through `asyncio.to_thread` replaced psycopg2; embeddings are batched and re-importing a file replaces its chunks; "TurboQuant" became a KV-cache lab whose memory figures are estimates; the container runs as the non-root user `app`; `topK`, uploads and other inputs are bounded.

Architectural decisions derived from the implemented code and the existing documentation.

---

## Infrastructure

**Docker Compose isolates PostgreSQL; Ollama stays on the host.**
Ollama needs direct access to the GPU. Containerizing it requires device passthrough configuration and complicates the setup. The solution was to leave it on the host and reach it through `host.docker.internal` from the API container.

**PostgreSQL instead of a dedicated vector database (Pinecone, Weaviate, Qdrant).**
pgvector is enough for the educational volume of this project, needs no additional service, and keeps the stack simple: one container fewer, no new API to learn.

**HNSW instead of IVFFlat.**
IVFFlat requires pre-training with a minimum number of vectors and degrades on small datasets. HNSW works correctly from the first inserted document, with no additional configuration.

---

## API and streaming

**FastAPI instead of Flask.**
FastAPI has native `async/await` support, automatic validation through Pydantic, and a `StreamingResponse` that accepts an `AsyncGenerator` directly. All three are needed for SSE without workarounds.

**SSE instead of WebSocket.**
The communication is unidirectional: the server sends tokens and the client only reads. SSE is simpler, works over HTTP, and needs no protocol upgrade.

**API routes registered before `StaticFiles`.**
FastAPI's `StaticFiles` captures any unrecognized route. If it were registered first, it would intercept `/api/*` before the routers. The order in `main.py` is deliberate.

**`X-Accel-Buffering: no` header on SSE responses.**
Nginx and other reverse proxies buffer responses by default. Without this header, the client receives all the tokens at once at the end of the generation, which ruins the streaming experience.

---

## Database

**`psycopg2` (synchronous) instead of `asyncpg`.**
psycopg2 is the most stable and best-documented PostgreSQL driver for Python. FastAPI automatically delegates synchronous calls to a threadpool. For simple INSERT/SELECT queries, the throughput difference is negligible.

**`ThreadedConnectionPool` with `minconn=1, maxconn=5`.**
Avoids creating a new connection per request without over-provisioning connections in Postgres. The pool is managed by the `get_db()` context manager.

**`autocommit=True` only for the initialization DDL.**
`CREATE EXTENSION`, `CREATE TABLE` and `CREATE INDEX` cannot run inside a transaction in PostgreSQL. The `init_db()` connection uses `autocommit` and is closed right after. All data queries use normal transactions through `get_db()`.

**Non-destructive automatic migration with `ALTER TABLE ADD COLUMN IF NOT EXISTS`.**
Lets instances created before file upload support evolve their schema without `docker compose down -v`. No ORM, no migration runner: the DDL lives in `init_db()`.

**Conditional `halfvec` for `EMBEDDING_DIM > 2000`.**
`vector` in pgvector supports up to 2000 dimensions for HNSW indexes. Models with larger dimensions need `halfvec`. The logic in `db.py` selects the type and the ops class automatically through `EMBEDDING_DIM`.

---

## Chunking and ingestion

**Recursive character text splitter with no external dependencies.**
The logic in `src/chunker.py` follows the same approach as LangChain's `RecursiveCharacterTextSplitter`, but is implemented in ~70 lines. It removes a heavy dependency for something that is conceptually simple.

**Sequential chunk ingestion instead of parallel.**
Ollama is single-threaded by default. Parallel requests end up queued anyway. Sequential processing is more predictable, avoids timeouts from an accumulation of pending requests, and simplifies error handling.

**20 MB limit per file.**
Larger files produce hundreds of chunks and can stall Ollama for minutes. 20 MB covers the vast majority of educational PDFs and DOCXs.

**Lazy import of `pypdf` and `python-docx` in `parsers.py`.**
The libraries are imported only when the corresponding file type is processed. This reduces the API start-up time and the base memory footprint.

---

## TurboQuant and backends

**Embeddings always through Ollama, regardless of the text backend.**
`llama-server` has no embeddings API that is simply compatible. Separating the responsibilities simplifies the code: Ollama → embeddings, configurable backend → text generation.

**Backend and TurboQuant state in memory (reset on restart).**
Both are settings of an experiment session, not persistent configuration. Restarting the server returns to the default state on purpose: this is the expected behavior for educational/laboratory use.

**KV cache formula based on the Gemma 3 12B architecture.**
`tokens × 2 × hidden_dim × layers × bytes_per_value`, where `hidden_dim = head_dim(256) × num_kv_heads(8) = 2048` and `layers = 48`. The values are hardcoded for Gemma 3 12B because it is the project's reference model. The formula is shown in the docs as educational material. If another model is used, the memory metrics will be wrong: this is a known and documented limitation, not a bug.

**TurboQuant metrics with the llama.cpp backend are estimates.**
llama-server exposes `prompt_tokens` and `completion_tokens` through `usage` in the final chunk, but it does not separate `prompt_eval_duration` from `eval_duration`. The `eval_duration` field receives the total inference time as an approximation. The `tokens_per_sec` and `memory_reduction` values are computed correctly, but `prompt_eval_ms` always shows as `0` for llama.cpp.

**Ring buffer of 50 records for TurboQuant metrics.**
No database, no disk. `collections.deque(maxlen=50)` guarantees that old metrics are discarded automatically: zero risk of a memory leak in long sessions.

---

## Non-Functional Requirements

### Security

| Requirement | Decision | Status |
|-------------|----------|--------|
| Non-root container | `USER appuser` in the Dockerfile: the uvicorn process runs without root privileges | ✅ |
| Dependencies without known CVEs | `pip-audit` in CI through `vet-sca-reusable.yml`; Dependabot active | ✅ |
| No secrets in code | TruffleHog on the git history through `trufflehog.yml` | ✅ |
| SAST with no blocking findings | Semgrep `auto` ruleset on every push/PR through `cicd.semgrep-reusable.yml` | ✅ |
| SQL injection (DDL) | Module constants with a documented nosemgrep: DDL cannot be parameterized in PostgreSQL | ✅ documented false positive |
| Prompt injection (LLM01) | The system prompt tells the model to use only the context; no sanitization of retrieved content | ⚠️ accepted for an educational project |
| Authentication | No authentication: all endpoints are public | ⚠️ accepted: local deployment |
| Malicious file uploads | 20 MB limit; extensions restricted to `{pdf,docx,md,txt}`; dependencies kept up to date | ✅ partially |

### Performance

| Requirement | Decision |
|-------------|----------|
| Ingestion does not block the server | Sequential chunk processing in FastAPI's threadpool |
| SSE streaming without buffering | `X-Accel-Buffering: no` header |
| Limited connection pool | `maxconn=5` in the `ThreadedConnectionPool` |
