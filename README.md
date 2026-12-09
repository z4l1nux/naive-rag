# naive-rag

**A transparent RAG you can read in an afternoon and build on for a year.**
FastAPI + PostgreSQL/pgvector + Ollama. No orchestration framework, no paid API, and a UI that shows what every stage of the pipeline is doing.

<p align="center">
  <a href="https://github.com/z4l1nux/naive-rag/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/z4l1nux/naive-rag/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="pgvector" src="https://img.shields.io/badge/pgvector-pg17-4169E1?logo=postgresql&logoColor=white">
  <img alt="Ollama" src="https://img.shields.io/badge/Ollama-local%20LLM-FF6600">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-green">
</p>

Retrieval-Augmented Generation (RAG) is usually taught through frameworks that hide the interesting parts. This project does the opposite: every stage is a small, readable module, and the web UI exposes the numbers behind it, so you can see *why* an answer came out the way it did.

It runs entirely on your machine: your documents and questions never leave it (the only downloads are models and container images).

## What you get

- **A complete pipeline**: upload PDF / DOCX / Markdown / text (or paste it), chunk, embed, store in pgvector with an HNSW index, retrieve by cosine similarity, optionally rerank, and stream the answer with its sources.
- **A UI that explains itself**: similarity scores next to every source, ↑/↓ rank changes after reranking, latency and tokens/second per request, and a banner that tells you exactly what to fix when Ollama or a model is missing.
- **Two generation backends**: Ollama (default) or any llama.cpp `llama-server`. Embeddings always come from Ollama.
- **An optional cross-encoder reranker** (`cross-encoder/ms-marco-MiniLM-L-6-v2`), switched on and off from the UI so you can compare.
- **A KV-cache lab** that estimates memory for FP16 / Q8_0 / Q4_0 cache types, and is explicit about what is measured and what is a calculation (see [below](#the-kv-cache-lab-and-what-it-does-not-do)).
- **Engineering you can copy**: nearly 400 hermetic tests that need no LLM, a multi-stage non-root Docker image, CI with SHA-pinned actions, SAST / secret / dependency scanning, and input limits on every endpoint.

## Architecture

```mermaid
flowchart LR
    subgraph Ingestion
        F["File or text"] --> P["Parse<br/>pypdf, python-docx"] --> C["Chunk<br/>recursive splitter"]
        C --> E1["Embed<br/>Ollama /api/embed"] --> DB[("PostgreSQL<br/>pgvector + HNSW")]
    end
    subgraph Query
        Q["Question"] --> E2["Embed query"] --> S["Vector search<br/>cosine, top-N"]
        S --> R{"Rerank?<br/>cross-encoder"} --> PR["Prompt<br/>fenced context"]
        PR --> G["Generate<br/>Ollama or llama.cpp"] --> OUT["SSE stream<br/>tokens, sources, metrics"]
    end
    DB --- S
```

| Stage | Where | Notes |
|---|---|---|
| Parse | [`src/parsers.py`](src/parsers.py) | PDF, DOCX, MD, TXT. Zip-bomb guard, encrypted-PDF handling. |
| Chunk | [`src/chunker.py`](src/chunker.py) | Recursive splitter: paragraph, then line, then sentence, then word. |
| Embed | [`src/embeddings.py`](src/embeddings.py) | Batched, with optional task prefixes (EmbeddingGemma wants them). |
| Store / search | [`src/db.py`](src/db.py) | psycopg 3, HNSW cosine index, atomic re-import, schema checks. |
| Rerank | [`src/reranker.py`](src/reranker.py) | Optional extra. Loads in the background; metrics keep no queries. |
| Prompt + stream | [`src/rag.py`](src/rag.py) | Context fencing, SSE events, both backends. |
| HTTP | [`src/main.py`](src/main.py), [`src/middleware.py`](src/middleware.py), [`src/routes/`](src/routes) | Validation and limits live here, including the request-size limit that applies while a body is still arriving. |
| Settings | [`src/config.py`](src/config.py) | Every environment variable, in one place. |

## Quick start (Docker)

You need [Docker](https://docs.docker.com/get-docker/) with Compose v2.24 or later (`docker compose version`) and [Ollama](https://ollama.com/download) with two models.

```bash
# 1. Ollama, on the host
ollama serve                         # leave it running in another terminal
ollama pull embeddinggemma:latest    # embeddings, 768 dimensions
ollama pull gemma4:latest            # answers

# 2. The app
git clone https://github.com/z4l1nux/naive-rag.git
cd naive-rag
docker compose up --build
```

Open <http://localhost:3001>, paste a paragraph (or drop a PDF on the **File** tab), and ask a question about it.

- The first build is large because the reranker brings PyTorch (the CPU build): about 2 GB. Set `WITH_RERANK=0` (in `.env` or the shell) before building to get a **306 MB** image without it; the UI then tells you the reranker is not installed.
- Ports are published on `127.0.0.1` only. The app has no authentication; read [Security](#security) before changing that.
- Linux: Ollama must listen on an address the container can reach, e.g. `OLLAMA_HOST=0.0.0.0 ollama serve`. Docker Desktop (macOS, Windows) works with Ollama's defaults.

## Run it locally (no Docker for the app)

```bash
uv sync --extra rerank         # drop `--extra rerank` to skip PyTorch
docker compose up -d postgres  # only the database
cp .env.example .env           # Windows: copy .env.example .env
uv run uvicorn src.main:app --reload --port 3001
```

```bash
uv run pytest                  # nearly 400 tests in under 30 s, no Ollama needed
uv run ruff check .
```

The integration tests need the database from `docker compose up -d postgres`; without it they are skipped. They create and drop their own throw-away databases, so your data is never touched.

## The KV-cache lab, and what it does not do

The second panel in the UI is called *KV cache lab* because it is easy to misread, so to be precise:

- **Profile A / Profile B** change `num_ctx` and `num_batch` on each Ollama request. That is request tuning. It does **not** quantize anything.
- **KV memory (est.)** is a formula (`tokens × 2 × hidden × layers × bytes per value`) using the cache type you declare with `KV_CACHE_TYPE`. The app cannot detect how your server stores its cache, so it asks.
- The **what-if chart** shows the same request under FP16, Q8_0 and Q4_0 using the real ggml block sizes (−47 % and −72 %, not the rounder −50 % / −75 %), plus one bar for the 3.5-bit rate that the TurboQuant paper (ICLR 2026) reports as quality-neutral. This project does **not** implement TurboQuant; that bar is a what-if only.
- Real KV quantization is a *server* setting: `OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve`, or `--cache-type-k/--cache-type-v` on llama.cpp's `llama-server`. [docs/turboquant.md](docs/turboquant.md) walks through it.

## Configuration

Copy `.env.example` to `.env`. Everything has a default; the ones you are most likely to change:

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | none | PostgreSQL connection string (Docker Compose sets it for you) |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Where Ollama listens |
| `EMBED_MODEL` / `EMBEDDING_DIM` | `embeddinggemma:latest` / `768` | Must agree. Changing the dimension needs a fresh database; the app refuses to start on a mismatch and says how to fix it. |
| `TEXT_MODEL` | `gemma4:latest` | The answering model |
| `EMBED_QUERY_PREFIX` / `EMBED_DOCUMENT_PREFIX` | empty | Task prefixes some embedding models are trained with |
| `KV_CACHE_TYPE` | `f16` | What your inference server uses, for the memory estimate |
| `MAX_FILE_SIZE_MB`, `MAX_CHUNKS_PER_FILE`, … | 20 / 5000 | Request limits |
| `BACKEND_TIMEOUT_SECONDS` | `300` | How long to wait for Ollama or llama-server before giving up |
| `MAX_CONTEXT_CHARS` | `12000` | Most retrieved text that goes into one prompt; lower-ranked chunks are dropped first |

`docker-compose.yml` adds `POSTGRES_*`, `BIND_ADDRESS`, `WITH_RERANK` and the `DOCKER_*_HOST` overrides; all are documented in `.env.example`.

## API at a glance

```
GET    /api/health                       dependency check (503 only if the database is down)

POST   /api/documents                    add a text document
GET    /api/documents                    list free-text documents
DELETE /api/documents/{id}               remove one free-text document

POST   /api/upload                       import a file (multipart: file, chunkSize, overlap)
GET    /api/documents/files              list imported files
DELETE /api/documents/files/{filename}   remove all chunks of a file

POST   /api/query                        ask; answer streams as Server-Sent Events
                                         (token, sources, reranker, metrics, error)

GET|POST /api/reranker/config            switch the reranker on/off, top-N / top-K
GET      /api/reranker/metrics           latency and rank-change history
GET|POST /api/turboquant/config          choose a request-tuning profile
GET      /api/turboquant/metrics         latency, tokens/s, KV memory estimate
GET|POST /api/backend/config             ollama | llamacpp
```

Interactive docs are served at <http://localhost:3001/docs>. The full reference, with status codes and limits, is in [docs/api.md](docs/api.md).

## Security

This is a lab and a starting point, not a hardened service. What it *does* do:

- Inputs are bounded (question length, `topK`, rerank `top_n`, file size, chunks per file) and validated before any expensive work.
- Uploads are limited by extension, read with a size cap, checked for decompression bombs, and stored under their base name only.
- Retrieved text is fenced inside `<context>` tags, every spelling of those tags inside it is escaped, and its size is capped. That is a mitigation, not a guarantee, against prompt injection through your documents.
- Request bodies are refused as soon as they pass the limit, while they are still arriving. NUL characters and lone surrogates are stripped, and calls to Ollama and llama.cpp time out.
- Reranker metrics never keep user questions; error responses do not echo exception text; all SQL is composed with `psycopg.sql`.
- The container runs as a non-root user on a read-only filesystem with dropped capabilities, and ports are bound to `127.0.0.1`.
- CI runs Semgrep, TruffleHog and `vet` on every pull request; actions are pinned by commit SHA; Dependabot proposes updates only after a 7-day cooldown.

What it does **not** do: **authentication, rate limiting, multi-tenancy.** Anyone who can reach the port can read, add and delete documents and spend your GPU. Put it behind a reverse proxy that authenticates before exposing it beyond your machine. Details and a production checklist: [docs/using-as-a-template.md](docs/using-as-a-template.md) and [SECURITY.md](SECURITY.md).

## Use it as a starting point, or to learn

- **Building on it?** [docs/using-as-a-template.md](docs/using-as-a-template.md): what to keep, what to delete, how to swap models and backends, and what a production version still needs.
- **Learning RAG?** [docs/learning-path.md](docs/learning-path.md): a guided order to read the code in, starting from the short [`rag.py`](rag.py) and its notebook [`rag.ipynb`](rag.ipynb), with exercises.

## Documentation

| | |
|---|---|
| [RAG concepts](docs/rag-concepts.md) | What RAG, embeddings and cosine similarity are, with the intuition |
| [Architecture](docs/architecture.md) | Data flow, modules, and why it is built this way |
| [Setup](docs/setup.md) | Docker, Ollama, llama.cpp, PostgreSQL, local development |
| [Chunking](docs/chunking.md) | How text is split, the parameters, the trade-offs |
| [API reference](docs/api.md) | Every endpoint, status code and limit |
| [KV cache lab](docs/turboquant.md) | What is real, what is estimated, and how to quantize for real |
| [`specs/`](specs) | The mission, roadmap and the written specs the features were built from |

## Project layout

```
naive-rag/
├── src/
│   ├── main.py            FastAPI app, error handling, static files
│   ├── config.py          every setting, with defaults
│   ├── errors.py          typed backend errors
│   ├── middleware.py      request-size limit, enforced while the body arrives
│   ├── textutil.py        text cleaning shared by routes, parsers and the pipeline
│   ├── db.py              pgvector schema, pool, queries
│   ├── embeddings.py      Ollama embeddings
│   ├── chunker.py         recursive text splitter
│   ├── parsers.py         PDF / DOCX / text extraction
│   ├── rag.py             prompt, retrieval, streaming
│   ├── reranker.py        optional cross-encoder
│   ├── turboquant.py      KV-cache memory estimator (see the lab section)
│   ├── backend.py         ollama | llama.cpp switch
│   └── routes/            documents, upload, query, settings, health
├── public/                vanilla HTML / CSS / JS, no build step
├── tests/                 hermetic suite and an in-process fake Ollama
├── rag.py, rag.ipynb      the minimal in-memory version, for learning
├── specs/                 mission, roadmap, feature specs
├── skills/                agent skills used to maintain the changelog and write specs
├── docs/
├── Dockerfile, docker-compose.yml
└── .github/               CI, security scans, Dependabot
```

## Contributing

Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Please report security problems privately, as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Use it for anything, including as the base of your own project.
