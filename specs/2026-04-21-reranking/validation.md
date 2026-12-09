# Validation: post-retrieval reranking

Smoke tests to verify that the reranker works correctly and does not regress the existing pipeline.

---

## Prerequisites

```bash
# Stack up (the image includes the reranker unless built with WITH_RERANK=0)
docker compose up --build -d
# Wait for "Database ready." in the logs

# At least 5 indexed documents with varied content
# (needed so top_n=10 has enough candidates)
```

---

## 1. Initial state (disabled by default)

```bash
curl -s http://localhost:3001/api/reranker/config | python3 -m json.tool
# Expected:
# {
#   "enabled": false,
#   "top_n": 10,
#   "top_k": 3
# }
```

Note: since v0.3.0 the response also carries `model`, `available`, `loaded`, `loading` and `error`.

---

## 2. Enable the reranker

```bash
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "top_n": 10, "top_k": 3}' \
  | python3 -m json.tool
# Expected: {"enabled": true, "top_n": 10, "top_k": 3}
```

Note: since v0.3.0 the response carries the extra fields from step 1, and the first call starts downloading and loading the model (~85 MB) in the background. Wait for `"loaded": true` in `GET /api/reranker/config` before step 4. Without the `rerank` extra the call returns 422 and says to run `uv sync --extra rerank`.

---

## 3. Invariant validation: top_n > top_k

```bash
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "top_n": 2, "top_k": 5}'
# Expected: HTTP 422 with a descriptive error message
```

---

## 4. Query with the reranker enabled: check the SSE event

```bash
curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "What is pgvector?", "topK": 3}'
# Expected: a sequence of SSE events:
#   data: {"type": "token", ...}          (many)
#   data: {"type": "sources", ...}        (top_k reranked docs)
#   data: {"type": "reranker", "record": {"latency_ms": ..., ...}}
#   data: {"type": "metrics", ...}        (KV-cache lab data)
```

Check that `sources` contains exactly `top_k` (3) documents.

Note: the `metrics` event is sent with every answer, not only when the KV-cache lab (formerly "TurboQuant") is enabled, and the `reranker` event also carries a `summary`.

---

## 5. Ranking comparison with and without the reranker

```bash
# Without the reranker
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": false, "top_n": 10, "top_k": 3}'

curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "your test question"}' \
  | grep '"type": "sources"' | sed 's/^data: //' | python3 -m json.tool

# With the reranker
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "top_n": 10, "top_k": 3}'

curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "your test question"}' \
  | grep '"type": "sources"' | sed 's/^data: //' | python3 -m json.tool
```

Compare the `id` and `similarity` of the docs in each response. With the reranker enabled, the order should differ from pure cosine similarity.

Note: the events are written as `data: {"type": "sources", ...}` (with a space after the colon), so the `grep` pattern has one, and `sed` strips the `data: ` prefix so that `json.tool` can parse the line.

---

## 6. Reranking metrics

```bash
# After at least 1 query with the reranker enabled:
curl -s http://localhost:3001/api/reranker/metrics | python3 -m json.tool
# Expected:
# {
#   "records": [{"latency_ms": ..., "rank_changes": [{"id": ..., "from": ..., "to": ...}], ...}],
#   "summary": {"count": ..., "avg_latency_ms": ..., "avg_rank_improvement": ...}
# }
```

Note: the plan called these fields `rank_before` / `rank_after` and `avg_rank_delta`. The implementation names them `rank_changes` and `avg_rank_improvement`.

---

## 7. Regression: the pipeline without the reranker must be identical to the previous one

```bash
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": false, "top_n": 10, "top_k": 3}'

curl -s -N -X POST http://localhost:3001/api/query \
  -H "Content-Type: application/json" \
  -d '{"question": "What is pgvector?", "topK": 3}'
# Expected: NO {"type": "reranker"} event in the stream
# The other events (token, sources, metrics) must work normally
```

---

## 8. Latency benchmark (spike)

A script to measure the reranker's latency in isolation, to be used in Step 0 of the plan. It needs the optional extra (`uv sync --extra rerank`):

```python
import time
# sentence-transformers
from sentence_transformers import CrossEncoder
model = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2")

query = "What is pgvector?"
chunks = ["test chunk " * 50] * 10  # simulates top_n=10

start = time.perf_counter()
pairs = [(query, c) for c in chunks]
scores = model.predict(pairs)
elapsed = (time.perf_counter() - start) * 1000
print(f"sentence-transformers: {elapsed:.1f}ms for {len(chunks)} pairs")
```

**Acceptance threshold:** < 2000ms on CPU for `top_n=10`.

---

## Cleanup

```bash
# Disable the reranker after the tests
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": false, "top_n": 10, "top_k": 3}'
```

---

## 9. Security (shift-left)

```bash
# SAST: 0 blocking findings
uv tool run semgrep --config auto src/ --text
# Expected: 0 blocking findings (the CI job runs: semgrep --config auto --severity=ERROR --error)

# SCA: 0 vulnerabilities
uv tool run --python 3.12 pip-audit --requirement <(uv export --no-hashes --no-dev)
# Expected: "No known vulnerabilities found"

# top_n with no absolute cap: behavior under an extreme value
curl -s -X POST http://localhost:3001/api/reranker/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "top_n": 50, "top_k": 3}'
# Expected: accepted (50 is the maximum); document the cross-encoder latency with 50 pairs

# Exposure of queries in the metrics
curl -s http://localhost:3001/api/reranker/metrics | python3 -c "
import sys, json
records = json.load(sys.stdin)['records']
for r in records:
    if 'query' in r:
        print('WARN: query field exposed:', r['query'][:50])
"
# Expected: nothing printed (the metrics no longer store the question)
```

Note: since v0.3.0 the server rejects `top_n` above 50 with HTTP 422 (before, 50 was only the UI maximum), and the `query` field is no longer stored. Before that, the expected result of the last check was "query field present: accepted for single-tenant educational use; in a multi-tenant environment, remove the query field from the metrics".

---

## Failure indicators

| Symptom | Probable cause |
|---------|----------------|
| `reranker` event missing with `enabled=true` | `reranker.rerank_with_record()` is not being called in `src/rag.py` |
| `sources` with more than `top_k` docs | `reranker.rerank()` is not truncating correctly |
| `sources` with `top_n` docs (no reduction) | Reranker enabled but returning the original list without cutting it |
| Total latency > 5s with the reranker | `top_n` too high or the model is not loaded on GPU |
| Error on the first query with the reranker (an `error` event in the stream) | The model could not be downloaded (see `error` in `GET /api/reranker/config`) or `sentence-transformers` is not installed (`uv sync --extra rerank`) |
| The `top_n > top_k` invariant does not return 422 | Validation missing in `POST /api/reranker/config` |
