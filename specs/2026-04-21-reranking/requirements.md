# Requirements: post-retrieval reranking

> **Status:** implemented in Phase 4. Later changes (v0.3.0): the model loads in the background when the reranker is first enabled (`GET /api/reranker/config` reports `available`, `loading`, `loaded` and `error`); the server caps `top_n` at 50 and `top_k` at 20; the metrics no longer keep the question; `sentence-transformers` and PyTorch moved to the optional `rerank` extra (`uv sync --extra rerank`).

Design decisions for Phase 4. The "Spike" section will be filled in with the real numbers after Step 0.

---

## Context and motivation

The current retrieval returns `top_k` chunks by **cosine similarity between embeddings** (bi-encoder). Bi-encoders are fast but produce approximate scores: the query embedding and the chunk embedding are generated independently, with no cross-attention between them.

A **cross-encoder** receives the concatenated `(query, chunk)` pair and produces a relevance score with full attention over both texts. It is slower, but significantly more precise at telling which chunk best answers the question.

The classic pattern is: a bi-encoder fetches `top_n` fast candidates → a cross-encoder reranks them down to the final `top_k`. `top_n` is typically 3–5× larger than `top_k`.

---

## Spike: decision criteria

**Ollama was ruled out as a reranking backend.** Ollama has no native rerank API. The documented workaround (generate an embedding of the concatenated `query + chunk` and use vector-magnitude heuristics) is not a real cross-encoder, and its own author admits it is a "simplified approach". It does not produce reliable relevance scores.

The two real candidates are `sentence-transformers` (in-process) and `llama-server /rerank` (local HTTP).

The choice between them will be guided by:

| Criterion | Weight |
|-----------|--------|
| Latency per (query, chunk) pair on CPU | High |
| No new server infrastructure | Medium |
| Resulting Docker image size | Medium |
| Ease of swapping models | Low |

**Acceptance threshold:** total reranking latency (for `top_n=10`) under 2s on CPU, so the streaming experience is not degraded.

> **Decision:** `sentence-transformers` with `cross-encoder/ms-marco-MiniLM-L-6-v2`.
> `llama-server /rerank` was ruled out because it is an experimental endpoint: it requires a version check and an extra GGUF download, with no practical advantage for local educational use.
> `sentence-transformers` delivers a real cross-encoder in ~5 lines, with an ~85MB model and no extra server.

---

## Reranker position in the pipeline

The reranker sits between `find_similar()` and context assembly in `src/rag.py`. This is deliberate:

- It does not affect the database: no change to the schema or the queries
- It does not affect embeddings: the embedding model stays the same
- It is completely optional: `enabled=False` returns the original pipeline intact

When disabled, `top_n` is not used. The pgvector query is made directly with `top_k` (current behavior preserved).

---

## Parameters `top_n` and `top_k`

- `top_n` (reranker input): how many candidates pgvector returns for the cross-encoder to evaluate. Default: `10`.
- `top_k` (reranker output): how many chunks go into the final context. Default: `3` (the same value as today).
- Invariant: `top_n > top_k`. The API returns 422 if it is violated.
- Raising `top_n` increases reranker latency linearly. Raising `top_k` increases the context size and the generation cost.

---

## In-memory state

Same pattern as `backend.py` and `turboquant.py`:

- `threading.Lock()` for thread safety
- State is reset when the server restarts (expected behavior for a lab)
- No persistence: it is the configuration of an experiment session

---

## Metrics and SSE event

The `{"type": "reranker", ...}` event is emitted **after** `sources` in the SSE stream. The client can ignore it if it is not displaying metrics. This keeps backward compatibility with clients that only consume `token` and `sources`.

The metric fields captured per inference:
- `rank_before` / `rank_after` per doc, to show how far each chunk moved up or down
- `score_cross_encoder`: the model's raw score
- `latency_ms`: total time of the reranking step (all pairs)

---

## What is not in this PR

- **Hybrid search** (pgvector + tsvector): backlog, separate scope
- **Fine-tuning the cross-encoder**: out of the educational scope
- **Multiple simultaneous reranker models**: a single active configuration at a time
- **Metrics persistence**: in-memory ring buffer (50 records), no database

---

## Non-Functional Requirements

### Security

| Requirement | Decision | Status |
|-------------|----------|--------|
| Query exposure in metrics | `/api/reranker/metrics` returns the `query` field: accepted for educational single-tenant use | ⚠️ accepted |
| Cap on top_n | No MAX_TOP_N on the server; the UI limits it to 50 | ⚠️ open |
| ML model supply chain | `cross-encoder/ms-marco-MiniLM-L-6-v2` is downloaded from Hugging Face without hash verification | ⚠️ accepted for educational use |
| Authentication on config endpoints | No authentication: any client can enable or disable the reranker | ⚠️ accepted: local deployment |

### Performance

| Requirement | Decision |
|-------------|----------|
| Model lazy-load | The cross-encoder is loaded on the first query: ~5s of latency, only on a cold start |
| Inference in an executor | `run_in_executor(None, reranker.rerank, ...)` avoids blocking the event loop |
| Reranking latency | Accepted threshold: < 2s for `top_n=10` on CPU (validated in the spike: ~400ms) |
