# Plan: Phase 4, post-retrieval reranking

Full delivery per the roadmap: technology spike → reranking logic → config API → comparative metrics.

---

## Step 0: Technology spike

Before any production code, validate the two candidate approaches.

- [ ] **Spike A: `sentence-transformers`**
  - Install `sentence-transformers` in an isolated environment (`uv add --dev`)
  - Load `cross-encoder/ms-marco-MiniLM-L-6-v2` (~85MB)
  - Measure: latency per (query, chunk) pair on CPU, memory footprint, Docker image size

- [ ] **Spike B: `llama-server /rerank`**
  - Check whether the current llama.cpp version has a `POST /rerank` endpoint
  - Download a cross-encoder model in GGUF (e.g. `ms-marco-MiniLM-L-6-v2.gguf`)
  - Measure: latency per pair, network overhead vs. in-process, API contract

- [ ] **Documented decision**: record in `requirements.md` which approach was chosen and why, with the spike numbers.

---

## Step 1: Reranking module

- [ ] `src/reranker.py`: state, configuration and scoring function
  - In-memory state: `{"enabled": false, "top_n": 10, "top_k": 3}` (thread-safe, same pattern as `backend.py`)
  - `get_config() → dict`
  - `set_config(enabled, top_n, top_k) → dict`
  - `rerank(query: str, docs: list[dict], top_k: int) → list[dict]`: receives the `top_n` docs from pgvector and returns `top_k` reordered by cross-encoder score; returns `docs` unchanged if `enabled=False`

---

## Step 2: Integration into the RAG pipeline

- [ ] `src/rag.py`: insert the call to the reranker between `find_similar()` and context assembly
  ```
  docs = find_similar(query_embedding, top_n)   # top_n increased
  docs = reranker.rerank(question, docs, top_k)  # reduces to top_k
  context = "\n\n".join(d["content"] for d in docs)
  ```
- [ ] `src/db.py`: no changes (the query already accepts a variable `top_k` through `LIMIT %s`)

---

## Step 3: Config API

- [ ] `src/main.py`: three new endpoints:
  - `GET  /api/reranker/config`: returns the current state
  - `POST /api/reranker/config`: changes `enabled`, `top_n`, `top_k`
  - Validation: `top_n > top_k`, both positive; invalid values return 422

---

## Step 4: Comparative metrics

- [ ] `src/reranker.py`: `record_metric(query, docs_before, docs_after, latency_ms) → dict`
  - Captures: position of each doc before and after reranking, score delta, latency
  - Ring buffer of 50 records (same pattern as `turboquant.py`)

- [ ] `src/main.py`: `GET /api/reranker/metrics` endpoint
  - Returns `{"records": [...], "summary": {"avg_latency_ms": ..., "avg_rank_delta": ...}}`

- [ ] `src/rag.py`: emit the SSE event `{"type": "reranker", "record": {...}}` after the `sources` event, when the reranker is active

---

## Step 5: Documentation

- [ ] `docs/reranking.md`: cross-encoder vs. bi-encoder concept, the `top_n`/`top_k` parameters, how to start the model, examples comparing results with and without the reranker
- [ ] `README.md`: add a row to the stack table and the endpoint to the API section
- [ ] `specs/tech-stack.md`: add the reranker to the main table, remove it from the gaps table
- [ ] `specs/roadmap.md`: mark the Phase 4 items as ✅
