---
spec: 2026-04-21-reranking
type: security
---

# Security: post-retrieval reranking

> Snapshot of the 2026-04-21 audit. Since then (v0.3.0) `top_n` is capped at 50 on the server, the metrics no longer store questions and the model loads in the background. The model supply-chain risk and the lack of authentication remain. See `specs/roadmap.md` (Phases 5 and 6) and `specs/tech-stack.md` for the current posture.

Analysis of the attack surface and the risks introduced by Phase 4 (the reranker).

---

## New entry points (Phase 4)

| Entry point | Method | Data received | Risk |
|-------------|--------|---------------|------|
| `POST /api/reranker/config` | JSON body | `enabled`, `top_n`, `top_k` | Shared state without authentication |
| `GET /api/reranker/metrics` | — | — | Exposure of the query history (the text of the questions) |

---

## LLM10: Unbounded Consumption, widened

**Risk:** With the reranker active, `top_n` determines how many candidates pgvector returns. A client can set `top_n=50` (the UI maximum), which inflates the retrieval cost and the cross-encoder inference time linearly.

**Existing mitigation:** `top_n > top_k` validation (returns 422 if violated). No absolute maximum for `top_n`.

**Recommended mitigation:** Add `MAX_TOP_N = 50` and `MAX_TOP_K = 20` on the server, regardless of what the client sends.

**Status:** ⚠️ Partially mitigated.

---

## History exposure through `/api/reranker/metrics`

**Risk:** `GET /api/reranker/metrics` returns the last 50 queries with their text (the `query` field). In an environment with several users, this exposes other users' questions.

**Location:** `src/reranker.py`: `_record_metric()` stores `query` in the ring buffer.

**Status:** ⚠️ Open: accepted for single-tenant educational use. With several users, it would require authentication on the endpoint or removing the `query` field from the metrics.

---

## Cross-encoder: unvalidated ML model

**Risk:** `cross-encoder/ms-marco-MiniLM-L-6-v2` is downloaded from Hugging Face on the first run. There is no hash/checksum verification. A swapped model (supply chain) could execute arbitrary code through `sentence_transformers`.

**Status:** ⚠️ Supply-chain risk: accepted for a local educational project. In production: pin the model version and verify the hash.

---

## Lazy-load and thread blocking

**Risk:** The model's lazy-load on the first query blocks the executor thread for ~5s while ~85 MB are loaded. It is not a direct security risk, but it could be used for a coordinated DoS (forcing a model reload through a restart plus simultaneous queries).

**Status:** ℹ️ Low risk: accepted.

---

## No authentication (inherited)

The reranker configuration endpoints inherit the same no-authentication model as the main pipeline. See `specs/2026-04-21-agents/security.md`.

**Status:** ⚠️ Accepted: educational project.
