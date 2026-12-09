# Setup

How to install, run and configure naive-rag. The shortest path is [Docker](#quick-start-with-docker) plus [Ollama](#ollama). The rest of this page covers the optional pieces, local development, every setting, and what to do when something does not work.

The app has no authentication. Keep it on your own machine unless you put a reverse proxy that authenticates in front of it (see [SECURITY.md](../SECURITY.md)).

Jump to: [Prerequisites](#prerequisites) | [Docker](#quick-start-with-docker) | [Ollama](#ollama) | [llama.cpp](#llamacpp-backend) | [PostgreSQL](#postgresql-with-pgvector) | [Local development](#local-development) | [Environment variables](#environment-variables) | [Windows](#windows-notes) | [Troubleshooting](#troubleshooting)

---

## Prerequisites

| Tool | Version | Needed for |
|---|---|---|
| Docker with Compose | Compose v2.24 or later (`docker compose version`) | Running the app and PostgreSQL. The Compose file marks `.env` as an optional `env_file`, which needs v2.24. |
| Ollama | A current release | Embeddings, and answers by default. It runs on the host, outside Docker. |
| uv | A recent release | Local development and running the tests. |
| Python | 3.12 or later | Local development. uv downloads it if it is missing. |
| llama.cpp | A recent build | Optional answer backend. |
| cmake and a C++ compiler | Any | Only to build llama.cpp yourself. Prebuilt binaries are published too. |

---

## Quick start with Docker

Install Ollama and pull the two models first ([Ollama](#ollama)), then:

```bash
git clone https://github.com/z4l1nux/naive-rag.git
cd naive-rag
docker compose up --build
```

Open <http://localhost:3001>. Start-up is complete when the log prints `Database ready.` and `docker compose ps` lists `api` as `healthy`.

The order in which you start things does not matter. The app only needs PostgreSQL to start; if Ollama is not running yet, the UI shows a banner that says what is missing (see [Troubleshooting](#troubleshooting)).

### What Compose does

- **`postgres`**: image `pgvector/pgvector:pg17`, data in the named volume `pgdata`, published on `127.0.0.1:5433` (container port 5432). Its healthcheck runs `pg_isready` every 5 seconds.
- **`api`**: built from the [`Dockerfile`](../Dockerfile) (multi-stage, runs as the non-root user `app`, uid 10001). It starts after PostgreSQL reports healthy and is published on `127.0.0.1:3001`.
- **Ports bind to `127.0.0.1` only.** Both published ports use `BIND_ADDRESS` (default `127.0.0.1`). Setting it to `0.0.0.0` exposes the unauthenticated app and PostgreSQL, with its default password, to your network. Do not do that without an authenticating reverse proxy in front and a different database password.
- **Hardening.** The root filesystem is read-only (`read_only: true`), `/tmp` is a tmpfs, all Linux capabilities are dropped (`cap_drop: [ALL]`) and `no-new-privileges` is on. The only writable places are `/tmp` and the `hf_cache` volume.
- **Volumes.** `pgdata` holds the database. `hf_cache` is mounted at `/home/app/.cache/huggingface` and keeps the reranker model, which is downloaded the first time the reranker is enabled, across rebuilds. Compose prefixes the names with the project name (for example `naive-rag_pgdata`).
- **Healthcheck** (defined in the Dockerfile): every 15 s, 5 s timeout, 3 retries, 20 s start period. It requests `/api/health` and passes while PostgreSQL is reachable. An unreachable Ollama does not fail it; it shows up as `"status": "degraded"` in the response. Docker only reports the health status, it does not restart an unhealthy container.
- **Reaching the host.** `extra_hosts: host.docker.internal:host-gateway` makes the host reachable as `host.docker.internal` from the container, on Linux too (Docker Desktop provides the name by itself). Ollama and llama-server run on the host, not in Compose: you install and start them yourself ([Ollama](#ollama), [llama.cpp backend](#llamacpp-backend)).

### Settings: `.env` and Compose

Compose reads a `.env` file next to `docker-compose.yml` in two ways:

1. For `${...}` substitution in the Compose file: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `BIND_ADDRESS`, `DOCKER_OLLAMA_HOST`, `DOCKER_LLAMACPP_HOST` and `WITH_RERANK`.
2. As an `env_file` for the `api` container, so everything else in `.env` (models, prefixes, limits, KV settings and so on) reaches the app.

The file is optional: every variable has a working default. Create it with `cp .env.example .env` (Windows: `copy .env.example .env`).

Compose sets four values itself, and they win over `.env`, because `localhost` means something else inside a container:

| Variable in the container | Value |
|---|---|
| `DATABASE_URL` | Built from the `postgres` service and the `POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD` settings (defaults `ragdb`, `raguser`, `ragpass`) |
| `OLLAMA_HOST` | `DOCKER_OLLAMA_HOST`, default `http://host.docker.internal:11434` |
| `LLAMACPP_HOST` | `DOCKER_LLAMACPP_HOST`, default `http://host.docker.internal:8080` |
| `PORT` | Always `3001` |

To point the container at another Ollama, set `DOCKER_OLLAMA_HOST`; setting `OLLAMA_HOST` in `.env` has no effect there. The app reads its settings once at start-up, so after editing `.env` recreate the container with `docker compose up -d --force-recreate`. The container always listens on 3001. To use another host port, change the left-hand number of the `ports` entry in `docker-compose.yml`.

### The reranker and the image size

The Docker image includes the optional reranker by default. That brings in PyTorch (the CPU build): the image is **2.09 GB** with it and **306 MB** without. To build without it:

```bash
WITH_RERANK=0 docker compose up --build     # or put WITH_RERANK=0 in .env
```

(PowerShell: `$env:WITH_RERANK = "0"; docker compose up --build`.) The Reranker panel in the UI then says the reranker is not installed. To add it later, remove the setting (the default is `1`) and rebuild.

### Everyday commands

```bash
docker compose up --build -d api    # rebuild and restart the app after changing code
docker compose logs -f api          # follow the app's log
docker compose up -d postgres       # start only the database
docker compose down                 # stop everything and keep the data
docker compose down -v              # stop and DELETE the volumes: the database and the cached reranker model
```

`docker compose restart api` does not pick up code changes: `src/` and `public/` are copied into the image when it is built.

---

## Ollama

Ollama creates every embedding and, by default, writes the answers. It runs on the host.

### Install and start

```bash
# Linux
curl -fsSL https://ollama.com/install.sh | sh

# macOS
brew install ollama
```

On Windows, and as a desktop app on macOS, use the installer from <https://ollama.com/download>.

The desktop apps and the Linux install script normally start the server for you. If nothing answers on port 11434, run `ollama serve` in a terminal and leave it open. To check:

```bash
curl http://127.0.0.1:11434/api/tags      # lists the installed models as JSON
```

### Pull the models

```bash
ollama pull embeddinggemma:latest   # embeddings, 768 dimensions: always needed
ollama pull gemma4:latest           # answers: needed while the Ollama backend is selected

ollama list                         # should show both
```

These are the defaults of `EMBED_MODEL` and `TEXT_MODEL`. If a model is missing, the UI banner names the exact `ollama pull` command to run. With the llama.cpp backend selected, only the embedding model is required. A model name without a tag means `:latest`.

### Reaching Ollama from the container

The container reaches the host at `host.docker.internal:11434`.

- **Docker Desktop (Windows and macOS)** works with Ollama's default settings (tested on Windows).
- **Linux:** Ollama listens on `127.0.0.1` by default, and a container cannot reach the host's loopback address. Make it listen on an address the container can reach, for example:

  ```bash
  OLLAMA_HOST=0.0.0.0 ollama serve
  ```

  If Ollama runs as a systemd service, set the variable in the service instead: run `sudo systemctl edit ollama.service`, add the lines below, then `sudo systemctl daemon-reload && sudo systemctl restart ollama`.

  ```ini
  [Service]
  Environment="OLLAMA_HOST=0.0.0.0:11434"
  ```

  Listening on `0.0.0.0` makes Ollama reachable from your network too, and Ollama has no authentication. Use a host firewall if the machine is not on a trusted network.

`OLLAMA_HOST` here is a setting of the Ollama server, in the shell or service that runs `ollama serve`. It is not this app's `OLLAMA_HOST`, which says where the app looks for Ollama. Do not export it in a shell profile that also starts the app: a variable that is already set in the environment wins over `.env`.

To test the connection from inside the container (the image has no `curl`, but it has Python):

```bash
docker compose exec api python -c "import urllib.request as u; print(u.urlopen('http://host.docker.internal:11434/api/tags', timeout=5).status)"
```

It prints `200` when Ollama is reachable.

### Change the models

Set the variables in `.env`, pull the new model, and restart the app (Docker: `docker compose up -d --force-recreate`).

```env
# any model available in Ollama
TEXT_MODEL=llama3.2
EMBED_MODEL=nomic-embed-text
# must match the embedding model's output size
EMBEDDING_DIM=768
```

Changing the embedding model needs care:

- The database column has a fixed size. If `EMBEDDING_DIM` changes, the existing database must be recreated (`docker compose down -v`) and your documents imported again. See [PostgreSQL with pgvector](#postgresql-with-pgvector).
- Even if two models have the same output size, their vectors are not comparable. The app checks the dimension, not which model made the vectors, so re-import everything after switching models.
- Some models are trained with task prefixes. Set `EMBED_QUERY_PREFIX` and `EMBED_DOCUMENT_PREFIX` for them (`.env.example` has the pair for EmbeddingGemma), and re-import: chunks stored without the prefix were embedded differently from queries that use it.

---

## llama.cpp backend

An optional second way to write the answers, through a `llama-server` that speaks the OpenAI-compatible API (`/v1/chat/completions`). It is useful when you want to choose how the server stores its KV cache, or run any GGUF model. Pick it in the UI; both backends can coexist. Embeddings always come from Ollama.

### 1. Get llama-server

Download a prebuilt binary from the [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases), or build it:

```bash
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp

# CPU only
cmake -B build
cmake --build build --config Release -j$(nproc)    # on macOS: -j$(sysctl -n hw.ncpu)

# NVIDIA GPU (needs the CUDA toolkit)
cmake -B build -DGGML_CUDA=ON
cmake --build build --config Release -j$(nproc)
```

The binary is `build/bin/llama-server`. The repository's `.gitignore` covers `llama.cpp/`, `models/` and `*.gguf`, so you can clone and download inside the project directory without polluting `git status`.

### 2. Download a model

The recommended model is Gemma 3 12B IT QAT Q4_0, the official Google GGUF (`gemma-3-12b-it-q4_0.gguf`, 8.07 GB). The defaults of `LLAMACPP_MODEL` and of the KV estimate describe it. The Hugging Face repository is gated: accept the Gemma license on the model page first, then log in with a token.

1. Open <https://huggingface.co/google/gemma-3-12b-it-qat-q4_0-gguf> and accept the license.
2. Create a token with the Read type at <https://huggingface.co/settings/tokens>, then log in. The `hf` command comes with the `huggingface_hub` package (`pip install -U huggingface_hub`).

   ```bash
   hf auth login
   ```

3. Download the model file:

   ```bash
   hf download google/gemma-3-12b-it-qat-q4_0-gguf \
     --repo-type model \
     --include "gemma-3-12b-it-q4_0.gguf" \
     --local-dir ./models/gemma-3-12b
   ```

The repository also holds `mmproj-model-f16-12B.gguf` (0.85 GB), the image projector, which text-only use does not need.

### 3. Start the server

```bash
./build/bin/llama-server \
  --model ./models/gemma-3-12b/gemma-3-12b-it-q4_0.gguf \
  --ctx-size 4096 \
  --host 0.0.0.0 \
  --port 8080
```

- `--port 8080` matches the default `LLAMACPP_HOST`.
- `--ctx-size 4096` is the context window: the prompt (rules, retrieved chunks and question) and the answer must fit in it. The default `MAX_CONTEXT_CHARS` (12,000 characters, about 3k tokens) is sized for that. If you raise `MAX_CONTEXT_CHARS`, raise `--ctx-size` as well.
- `--host 0.0.0.0` lets the Docker container reach the server through `host.docker.internal` on Linux. The same rule and the same caution apply as for Ollama. llama-server's own default is `127.0.0.1`.
- Without further options the KV cache is stored in `f16`. To store it quantized, add `--cache-type-k q8_0 --cache-type-v q8_0` (or `q4_0`), and set `KV_CACHE_TYPE` to the same value in `.env` so that the app's memory estimate matches: the app cannot detect how the server stores its cache, and it does not quantize anything itself. The real sizes, flash attention, the Ollama equivalent and how to read the lab's numbers are in [turboquant.md](turboquant.md).
- To check the server, open <http://127.0.0.1:8080>: llama-server serves its own chat page there.

### 4. Switch to it in the UI

Open the **KV cache lab** panel above the question box and click **llama.cpp** in the **BACKEND** row. **Ollama** switches back. The switch is instant, and it is not saved: the app starts on Ollama again after a restart.

| Variable | Default | |
|---|---|---|
| `LLAMACPP_HOST` | `http://127.0.0.1:8080` | Where the app finds llama-server. Under Docker, Compose replaces it with `DOCKER_LLAMACPP_HOST` (default `http://host.docker.internal:8080`). |
| `LLAMACPP_MODEL` | `gemma-3-12b` | Sent as the `model` field of every request. A server started with a single `--model` answers with that model whatever name it receives, so this is only a label. |

The health check does not look at llama-server. If it is down, the failure appears as an error in the answer (`No llama.cpp server at ...`).

---

## PostgreSQL with pgvector

Compose runs it for you, with the image `pgvector/pgvector:pg17`.

| | |
|---|---|
| Host port | `127.0.0.1:5433` (container port 5432), which leaves 5432 free for a PostgreSQL you may already run |
| Database, user, password | `ragdb`, `raguser`, `ragpass` (`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`) |
| Connection string | `postgres://raguser:ragpass@127.0.0.1:5433/ragdb` |
| Data | The named volume `pgdata` |

```bash
docker compose up -d postgres                              # only the database
docker compose exec postgres psql -U raguser -d ragdb      # a SQL shell
```

- **Credentials.** The defaults are for local use. `POSTGRES_PASSWORD` is embedded in `DATABASE_URL`, so use URL-safe characters. The `POSTGRES_*` values are applied only when the volume is first created: changing them later does not change an existing database (the app then fails with `password authentication failed`).
- **Schema.** The app creates the `vector` extension, the `documents` table and its indexes at start-up. See [Data model](architecture.md#data-model).
- **Reset.** `docker compose down -v` deletes the volumes (all documents, and the cached reranker model) so the next start begins empty.
- **`EMBEDDING_DIM` mismatch.** The embedding column has a fixed size. If `EMBEDDING_DIM` does not match the existing table, the app refuses to start. The error ends with this line (the numbers are examples):

  ```text
  src.db.SchemaMismatch: The documents table stores embeddings as vector(768), but EMBEDDING_DIM=1024 needs vector(1024). Either set EMBEDDING_DIM to match the table, or start from an empty database (docker compose down -v) and re-import your documents.
  ```

  Up to 2000 dimensions use `vector`; 2001 to 4000 use `halfvec` (the HNSW index limits). Values outside 1 to 4000 are rejected. If `EMBED_MODEL` itself returns a different size than `EMBEDDING_DIM`, imports and questions fail with a message that names both numbers (see [Troubleshooting](#troubleshooting)).
- **Your own PostgreSQL.** Set `DATABASE_URL`. The server needs pgvector installed (0.7.0 or later for `halfvec`), and the app's user must be able to run `CREATE EXTENSION IF NOT EXISTS vector` (the app runs it at every start-up) and create tables. The tests also need a user that can `CREATE DATABASE`.

---

## Local development

This runs the app on your machine and PostgreSQL in Docker. Ollama is needed only to see real answers: the tests use an in-process fake.

### Install

```bash
# uv, Linux or macOS
curl -LsSf https://astral.sh/uv/install.sh | sh

# uv, Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```bash
uv sync --extra rerank     # runtime + dev dependencies + the reranker (brings PyTorch)
uv sync                    # the same without the reranker
uv sync --no-dev           # runtime dependencies only (what the Docker image installs)
```

- `uv sync` installs the `dev` group by default: pytest, pytest-asyncio, ruff, ipykernel and numpy.
- `--extra rerank` adds `sentence-transformers` and PyTorch. On Linux the CPU build of PyTorch is used, which avoids several GB of CUDA libraries.
- `uv sync` is exact: running it without `--extra rerank` removes the reranker packages again.
- Without the extra the app runs normally, and the Reranker panel says `not installed — run: uv sync --extra rerank`.

### Configure and run

```bash
docker compose up -d postgres        # only the database
cp .env.example .env                 # Windows: copy .env.example .env
uv run uvicorn src.main:app --reload --port 3001
```

Run the last command from the repository root. `--reload` restarts the server when you save a Python file. Open <http://localhost:3001>. Interactive API docs are at <http://localhost:3001/docs>.

- `DATABASE_URL` has no default. Without it the app stops at start-up with `DATABASE_URL is not set. Copy .env.example to .env or export it.`
- Settings are read once at start-up: restart the app after editing `.env`. Variables already set in your shell win over `.env`.
- The port is the one you pass to `--port`. The app code does not read `PORT`.

### Run the tests

```bash
uv run pytest                          # the whole suite takes under 30 s
uv run ruff check .
uv run ruff format --check .
```

- The suite needs no Ollama (an in-process fake stands in for it) and no PyTorch.
- The integration tests need PostgreSQL with pgvector (`docker compose up -d postgres`). When no server answers, they are skipped.
- `TEST_DATABASE_URL` says which server the tests use. The default, `postgres://raguser:ragpass@127.0.0.1:5433/ragdb`, is the Compose database. The tests connect to it only to create a throw-away database named `naive_rag_test_<random>`, which they drop when the session ends, so your data is never touched. The user needs the `CREATEDB` privilege. To use another server, set the variable in your shell (PowerShell: `$env:TEST_DATABASE_URL = "..."`).
- To try the app with no Ollama installed, run the fake as a server: `uv run uvicorn tests.fake_ollama:app --port 11434`. Its embeddings are hashed bags of words and its answers just echo the context, so use it to explore the UI, never to judge quality.

### The teaching script and notebook

`rag.py` and `rag.ipynb` are a minimal, in-memory RAG that is separate from the app. They need Ollama running with the two models, and numpy (installed with the dev group).

```bash
uv run python rag.py
```

For the notebook, open `rag.ipynb` in VS Code, choose **Select Kernel** and pick the project's `.venv`. See [learning-path.md](learning-path.md).

---

## Environment variables

Every variable the app reads is declared in [`src/config.py`](../src/config.py) and documented in [`.env.example`](../.env.example). Values are read once, at start-up.

### Application

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | none (required) | PostgreSQL connection string. Compose sets it for the container. |
| `EMBEDDING_DIM` | `768` | Size of the embedding vectors. Must equal the output size of `EMBED_MODEL`. An integer from 1 to 4000: `vector` up to 2000, `halfvec` above. The app refuses to start if the existing table disagrees. |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Where the app finds Ollama. Under Docker, Compose replaces it with `DOCKER_OLLAMA_HOST`. |
| `EMBED_MODEL` | `embeddinggemma:latest` | Ollama embedding model. Embeddings always come from Ollama. |
| `TEXT_MODEL` | `gemma4:latest` | Ollama model that writes the answers (Ollama backend). |
| `EMBED_QUERY_PREFIX` | empty | Text added in front of every question before it is embedded. EmbeddingGemma was trained with `task: search result \| query: `. |
| `EMBED_DOCUMENT_PREFIX` | empty | Text added in front of every chunk before it is embedded. EmbeddingGemma was trained with `title: none \| text: `. Re-import your documents after changing it. |
| `EMBED_BATCH_SIZE` | `32` | Chunks per `/api/embed` request (at least 1). |
| `BACKEND_TIMEOUT_SECONDS` | `300` | How long to wait for Ollama or llama.cpp between two network reads, in seconds (at least 5). A model that is still loading counts as waiting. Connecting is always capped at 5 s. |
| `RERANK_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Cross-encoder for the reranker. Needs the `rerank` extra. The default model is a download of about 85 MB the first time the reranker is enabled. |
| `LLAMACPP_HOST` | `http://127.0.0.1:8080` | Where the app finds llama-server. Under Docker, Compose replaces it with `DOCKER_LLAMACPP_HOST`. |
| `LLAMACPP_MODEL` | `gemma-3-12b` | Model name sent to llama-server. A label for a single-model server. |
| `KV_CACHE_TYPE` | `f16` | How your inference server stores its KV cache: `f16`, `q8_0` or `q4_0`. Only the memory estimate uses it. Any other value stops the app at start-up. |
| `KV_HIDDEN_DIM` | `2048` | Width of K (or V) per layer, for the estimate: head dimension x KV heads. The default describes Gemma 3 12B (256 x 8). |
| `KV_LAYERS` | `48` | Number of layers, for the estimate. |
| `MAX_FILE_SIZE_MB` | `20` | Largest upload accepted. |
| `MAX_CHUNKS_PER_FILE` | `5000` | An upload that would produce more chunks is rejected. |
| `MAX_DOCUMENT_CHARS` | `8000` | Longest free-text document (it becomes one embedding, about 2k tokens). |
| `MAX_QUESTION_CHARS` | `4000` | Longest question. |
| `MAX_CONTEXT_CHARS` | `12000` | Most retrieved text that goes into one prompt (about 3k tokens). Chunks that do not fit are dropped, lowest-ranked first. The best chunk is always kept, and cut if it alone is over the limit. While a KV cache lab profile sets `num_ctx`, the limit is also capped at twice that value (8,192 characters for both profiles). Raise it if your model runs with a bigger context window. |
| `LOG_LEVEL` | `INFO` | Log level for the app and its libraries: `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`, in any case. uvicorn's own messages follow its `--log-level` option instead. An unknown name stops the app at start-up. |
| `PORT` | `3001` | Docker image only: the port uvicorn listens on inside the container. The Dockerfile's start command and healthcheck read it, and Compose sets it to 3001. The app code does not read it: for a local run, use `--port`. |

Some limits are fixed in code and not configurable: `topK` (and the reranker's `top_k`) is at most 20, the reranker's `top_n` is at most 50 and must be greater than `top_k`, `chunkSize` is 100 to 8000, and a JSON request body is at most 256 KB. The full list is in the [API reference](api.md#limits).

### Docker Compose only

Read by `docker-compose.yml`, not by the app.

| Variable | Default | Description |
|---|---|---|
| `POSTGRES_DB` | `ragdb` | Database created in the PostgreSQL container and used in the container's `DATABASE_URL`. |
| `POSTGRES_USER` | `raguser` | Database user. |
| `POSTGRES_PASSWORD` | `ragpass` | Database password. Use URL-safe characters. |
| `BIND_ADDRESS` | `127.0.0.1` | Host address that both published ports (3001 and 5433) bind to. |
| `DOCKER_OLLAMA_HOST` | `http://host.docker.internal:11434` | The container's `OLLAMA_HOST`. |
| `DOCKER_LLAMACPP_HOST` | `http://host.docker.internal:8080` | The container's `LLAMACPP_HOST`. |
| `WITH_RERANK` | `1` | Build argument. `0` builds the image without PyTorch and the reranker. |

The `POSTGRES_*` values take effect only when the `pgdata` volume is created.

### Tests only

| Variable | Default | Description |
|---|---|---|
| `TEST_DATABASE_URL` | `postgres://raguser:ragpass@127.0.0.1:5433/ragdb` | Server on which the tests create their throw-away databases. |

### Import limits

A file is rejected when it is larger than `MAX_FILE_SIZE_MB`, when its extension is not `pdf`, `docx`, `md` or `txt`, or when it would produce more than `MAX_CHUNKS_PER_FILE` chunks (the app refuses early when the text is longer than `MAX_CHUNKS_PER_FILE` x `chunkSize` characters). A `.docx` that unpacks to more than 100 MB, holds more than 5,000 files or more than a million XML tags is rejected as a possible zip or XML bomb. `chunkSize` must be between 100 and 8000 characters, and `overlap` at most half of `chunkSize`. Independently of these checks, a request body larger than 256 KB (JSON endpoints) or `MAX_FILE_SIZE_MB` plus 1 MB (`/api/upload`) is refused with 413. Large files take a while: every chunk needs an embedding (requested in batches of `EMBED_BATCH_SIZE`), and the import request stays open until the whole file is stored.

---

## Windows notes

- **Use `127.0.0.1`, not `localhost`.** On Windows `localhost` is tried over IPv6 first, and each new connection then waits about 2 seconds for that attempt to fail. The defaults in the code and in `.env.example` use `127.0.0.1` for this reason. Do the same in `DATABASE_URL`, `OLLAMA_HOST` and `LLAMACPP_HOST`.
- **Create `.env` with `copy .env.example .env`.** It works in both `cmd` and PowerShell. `cp` does not exist in `cmd`.
- **Environment variables for one command.** In PowerShell: `$env:WITH_RERANK = "0"; docker compose up --build`. In `cmd`: `set WITH_RERANK=0` on its own line, then the command.
- **psycopg and the event loop.** psycopg's async mode cannot run on `ProactorEventLoop`, the default asyncio event loop on Windows. It raises `Psycopg cannot use the 'ProactorEventLoop' to run in async mode.` The app avoids the problem by using psycopg's synchronous connection pool in worker threads ([why](architecture.md#design-decisions)), so no event-loop workaround is needed. If you add code that uses psycopg's async API, run it on a selector event loop.
- **Docker Desktop** provides `host.docker.internal`, and Ollama's default settings work (tested on Windows), so `OLLAMA_HOST=0.0.0.0` is not needed.
- **Install uv** with the PowerShell line in [Local development](#install).

---

## Troubleshooting

### The status banner

The banner above the chat appears when `GET /api/health` reports a problem. The page checks again when the window regains focus and every 20 seconds, so the banner clears itself once you fix the cause. You can read the same data yourself with `curl http://localhost:3001/api/health`. For example, with Ollama down:

```json
{
  "status": "degraded",
  "version": "0.3.0",
  "database": {"ok": true},
  "ollama": {
    "ok": false,
    "host": "http://host.docker.internal:11434",
    "missing_models": [],
    "message": "Cannot reach Ollama at http://host.docker.internal:11434. Is it running? Start it with `ollama serve`."
  }
}
```

The endpoint answers 200 for `ok` and `degraded`, and 503 only when the database is down.

| Message | Meaning and fix |
|---|---|
| `Cannot reach the server.` | The browser got no answer from the app. Check that it is running: `docker compose ps` and `docker compose logs api` (or the uvicorn terminal for a local run), and check the port. |
| `The database is not reachable. Is PostgreSQL running (docker compose up -d postgres)?` | The app is up but cannot query PostgreSQL. Run `docker compose up -d postgres` and wait until `docker compose ps` shows it `healthy`. For a local run, check that `DATABASE_URL` uses host `127.0.0.1` and port `5433`. |
| `Cannot reach Ollama at http://127.0.0.1:11434. Is it running? ...` | Nothing answers at `OLLAMA_HOST`. Start Ollama (`ollama serve`) and test with `curl http://127.0.0.1:11434/api/tags`. |
| The same message under Docker, with the host `http://host.docker.internal:11434`, although Ollama is running | **Linux:** Ollama listens on `127.0.0.1` only, so the container cannot reach it. Make it listen on `0.0.0.0` ([Reaching Ollama from the container](#reaching-ollama-from-the-container)) and test from inside the container. A host firewall that blocks traffic from the Docker network to port 11434 gives the same symptom. **Windows and macOS:** Ollama is probably not running. |
| `Missing models. Run: ollama pull embeddinggemma:latest; ollama pull gemma4:latest` | Run the commands the banner lists. The text model is only required while the Ollama backend is selected. |

### Start-up errors

If the app or the container exits right after starting, read the end of the log (`docker compose logs api`, or the uvicorn terminal). uvicorn finishes with `Application startup failed. Exiting.`

| Message | Meaning and fix |
|---|---|
| `DATABASE_URL is not set. Copy .env.example to .env or export it.` | A local run without `.env`. Create it. Compose sets this variable itself. |
| `The documents table stores embeddings as vector(768), but EMBEDDING_DIM=1024 needs vector(1024). ...` | The database was created for another embedding size. Set `EMBEDDING_DIM` back, or start from an empty database with `docker compose down -v` (this deletes your documents) and import them again. |
| `EMBEDDING_DIM must be between 1 and 4000, got 5000` | Choose a smaller embedding size. 4000 is the limit of pgvector's HNSW index on `halfvec`. |
| `EMBEDDING_DIM must be an integer, got 'abc'` | Any numeric variable with a non-numeric value produces this message, naming the variable. Fix it in `.env`. |
| `KV_CACHE_TYPE must be one of ('f16', 'q8_0', 'q4_0'), got 'q5_0'` | Use one of the three values. |
| `ValueError: Unknown level: 'LOUD'` | `LOG_LEVEL` is not a logging level. Use `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |
| An `OperationalError` that mentions `Connection refused` or `password authentication failed for user "raguser"` | PostgreSQL is not running, or the credentials do not match. The `POSTGRES_*` values apply only when the `pgdata` volume is created: after changing the password, either reset the volume with `docker compose down -v` (this deletes the data) or change the role's password in `psql`. |

### Answers and imports

These appear in the chat as an error message, or as the `detail` of an HTTP error.

| Message | Meaning and fix |
|---|---|
| `'embeddinggemma:latest' returns 1024-dimensional vectors but EMBEDDING_DIM=768. ...` | `EMBED_MODEL` and `EMBEDDING_DIM` disagree. Set `EMBEDDING_DIM` to the model's output size. If the database already holds data, recreate it (`docker compose down -v`) and re-import. |
| `Ollama could not embed with 'X': ... If the model is missing, run ...` | Ollama refused the request. After the colon is Ollama's own error. If the model is not pulled, run `ollama pull X`. |
| `Ollama could not generate with 'Y': ...` | The same for `TEXT_MODEL`. |
| `No llama.cpp server at http://127.0.0.1:8080. Start llama-server before using this backend.` | Start llama-server, or switch back to Ollama. Under Docker the server must listen on an address the container can reach, and `DOCKER_LLAMACPP_HOST` must point to it. |
| `The llama.cpp server is busy or still loading its model: try again in a moment.` | llama-server answered HTTP 503. Wait until its log says the model is loaded. |
| `The llama.cpp server rejected the request. The prompt may be longer than its context size ...` | llama-server answered HTTP 400, usually because the prompt does not fit in `--ctx-size`. Start it with a larger `--ctx-size`, or lower `MAX_CONTEXT_CHARS` or the number of chunks per question. |
| `The llama.cpp server answered HTTP 500. See the application log for details.` | llama-server returned another error status. The app logs what the server said, and so does the server's own log. |
| `Ollama did not answer within 300 s. A large model can take a while to load: try again, or raise BACKEND_TIMEOUT_SECONDS.` | Ollama accepted the connection but then sent nothing for `BACKEND_TIMEOUT_SECONDS` (the number in the message is the setting). Loading a big model can take that long on a slow disk. Try again, or raise the setting. |
| `The llama.cpp server did not answer within 300 s.` | The same for llama-server. The model or the prompt may be too heavy for the hardware. Not being able to connect within 5 s is reported as `No llama.cpp server at ...` instead. |
| `The connection to Ollama failed (ReadError).` or `The connection to llama.cpp failed (...)` | The connection dropped half-way, for example because the server crashed or was restarted. The name in brackets varies. Check the server's own log. |
| `Something went wrong while answering. See the server logs.` | An unexpected error. The details are in the app's log, not in the response. |
| `No documents found in the knowledge base. Add some text or import a file first.` | Not an error: the knowledge base is empty. |
| `The request body exceeds the 256 KB limit for this endpoint.` | The JSON request (a question or a free-text document) is larger than 256 KB, which is a fixed limit. An upload gets the same message, with a larger number, when its body is bigger than `MAX_FILE_SIZE_MB` plus 1 MB. |
| `The file exceeds the 20 MB limit.` and other import rejections | Raise `MAX_FILE_SIZE_MB` or `MAX_CHUNKS_PER_FILE`, use a larger chunk size, split the file, or fix the file. Messages such as `The file holds more text than 5000 chunks of 1000 characters can hold. ...`, `No text found in the file (a scanned PDF needs OCR, which is not supported).`, `The PDF is password-protected.` and `The file is not valid UTF-8 text. Re-save it as UTF-8 and try again.` say what is wrong. The status codes are in [api.md](api.md). |

### Ports already in use

| Message | Fix |
|---|---|
| Docker: `Bind for 127.0.0.1:3001 failed: port is already allocated` (when a program outside Docker holds the port, Linux says `listen tcp4 127.0.0.1:3001: bind: address already in use`, and Windows `... Only one usage of each socket address (protocol/network address/port) is normally permitted`) | Another program holds port 3001 or 5433. It can be a local uvicorn, or another Compose project (for example an older copy of this one). Find it with `lsof -i :3001` (Linux, macOS) or `netstat -ano \| findstr :3001` (Windows), and stop it. Or publish on another host port by changing the left-hand number in `ports:` of `docker-compose.yml`, for example `"${BIND_ADDRESS:-127.0.0.1}:3002:3001"`. If you move PostgreSQL, change the port in `DATABASE_URL` for local runs too. |
| uvicorn: `address already in use` (on Windows: `only one usage of each socket address`) | Stop the other process, or pass another `--port`. A container already published on 3001 blocks a local run on the same port. |
| `ollama serve`: `listen tcp 127.0.0.1:11434: bind: address already in use` | Ollama is already running (the desktop app or a service). You do not need to start it. |

### Reranker

| What you see | Meaning and fix |
|---|---|
| `not installed — run: uv sync --extra rerank` in the Reranker panel, or an HTTP 422 `Reranking needs the optional dependencies: uv sync --extra rerank` when you switch it on | The `rerank` extra is missing. Local run: `uv sync --extra rerank`, then restart the app. Docker: the image was built with `WITH_RERANK=0`. Rebuild with it set to `1`, the default: `WITH_RERANK=1 docker compose up --build`. |
| The badge says `LOADING MODEL…` | The cross-encoder (about 85 MB) is downloading from Hugging Face, which happens the first time the reranker is enabled and needs internet access. The panel polls `GET /api/reranker/config` until `loading` is `false`. A question asked in the meantime waits for the load to finish instead of failing. The model is cached afterwards: in the `hf_cache` volume under Docker, in `~/.cache/huggingface` for a local run. |
| `Could not load the model: The reranking model '...' could not be loaded (OSError). Check the network connection and the server logs, ...` in the panel | The download or the load failed (no internet, full disk). The text after the colon is the `error` field of `GET /api/reranker/config`; the exception name in brackets varies, and the full traceback is in the app's log under `Could not load the reranker model`. After a failure, questions fail at once with the same message instead of downloading again. Fix the cause, then switch the reranker off and on to try again. |

### Other

| Symptom | Meaning and fix |
|---|---|
| `docker compose up` fails with an error about `env_file` in `docker-compose.yml` | Compose is older than v2.24. Check `docker compose version` and update. |
| Every connection to PostgreSQL or Ollama takes about 2 seconds on Windows | A URL uses `localhost`. Use `127.0.0.1` ([Windows notes](#windows-notes)). |
| A setting in `.env` has no effect | The app reads settings once at start-up: restart it (Docker: `docker compose up -d --force-recreate`). Under Docker, `DATABASE_URL`, `OLLAMA_HOST`, `LLAMACPP_HOST` and `PORT` are set by Compose and ignore `.env`; use `DOCKER_OLLAMA_HOST` and `DOCKER_LLAMACPP_HOST` instead. |
