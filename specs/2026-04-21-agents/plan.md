# Plan: naive-rag (retroactive)

Record of the completed tasks, derived from the state of the code at the time.

---

## Phase 1: Core RAG

- [x] Minimal educational script `rag.py` (root): pipeline with in-memory embeddings, no database
- [x] Notebook `rag.ipynb`: an explorable, step-by-step version of the same script
- [x] `src/embeddings.py`: Ollama `AsyncClient`, exposes `get_embedding(text)` and `client`
- [x] `src/db.py`: `init_db()` with idempotent DDL, `ThreadedConnectionPool`, `find_similar()` with cosine distance through the `<=>` operator
- [x] `src/chunker.py`: recursive character text splitter; cascading separators `\n\n > \n > ". " > " "`; context overlap between chunks
- [x] `src/rag.py`: `rag_stream()` as an `AsyncGenerator` that produces SSE lines: tokens, sources and metrics
- [x] `src/routes/query.py`: `POST /api/query` with `StreamingResponse` and anti-buffering headers
- [x] `src/main.py`: FastAPI with a `lifespan` for `init_db()`, routes mounted before `StaticFiles`
- [x] `public/`: vanilla frontend (HTML + CSS + JS) served as static files
- [x] `docker-compose.yml` + `Dockerfile`: API and PostgreSQL in containers; Ollama on the host

## Phase 2: File ingestion

- [x] `src/parsers.py`: `extract_text()` for PDF (`pypdf`), DOCX (`python-docx`), MD, TXT; `validate_file()` with the list of supported extensions; lazy import of the heavy libraries
- [x] `src/routes/upload.py`: multipart `POST /api/upload`; 20 MB limit; `chunkSize` and `overlap` through `Form`; sequential ingestion of chunks
- [x] `src/routes/documents.py`: full CRUD: `POST/GET/DELETE /api/documents` (standalone docs) + `GET/DELETE /api/documents/files` (by `source_file`)
- [x] `src/db.py`: non-destructive automatic migration: `ALTER TABLE ADD COLUMN IF NOT EXISTS source_file TEXT` and `chunk_index INTEGER`
- [x] `src/db.py`: `list_files()` grouped by `source_file` with a chunk count; batch `delete_file()`

## Phase 3: Alternative backends and TurboQuant

- [x] `src/backend.py`: in-memory backend state (`ollama | llamacpp`), thread-safe with `threading.Lock`
- [x] `src/rag.py`: llama.cpp branch through `httpx.AsyncClient`, streaming from the OpenAI-compatible `llama-server` API; collects `usage` from the final chunk for metrics
- [x] `src/turboquant.py`: mode state (`off | standard | aggressive`), KV memory formula (`tokens × 2 × hidden_dim × layers × bpv`), ring buffer of 50 metrics, `get_summary()` with averages per mode
- [x] `src/main.py`: `GET/POST /api/turboquant/config`, `GET /api/turboquant/metrics`, `GET/POST /api/backend/config` endpoints
- [x] `src/db.py`: automatic `halfvec` support for `EMBEDDING_DIM > 2000` (ops class and cast type adjusted)
- [x] `docs/turboquant.md`: documentation of the formula, the modes, the endpoints and how to start llama-server
