"""
reranker.py — cross-encoder reranking (optional; needs ``uv sync --extra rerank``).

Vector search is a *bi-encoder*: query and chunk are embedded separately and compared
with cosine similarity.  Fast, but coarse.  A *cross-encoder* reads (query, chunk) together
with full attention across both texts, which is slower but scores relevance far better.
So we use each for what it is good at:

    pgvector  ->  top-N candidates (cheap)  ->  cross-encoder  ->  top-K for the prompt

State is in-memory and process-wide; it resets when the app restarts.
"""

from __future__ import annotations

import importlib.util
import logging
import threading
import time
from collections import deque

from . import config

log = logging.getLogger(__name__)


class RerankerUnavailable(RuntimeError):
    """The optional reranking dependencies are not installed."""


_lock = threading.Lock()
_state: dict = {"enabled": False, "top_n": 10, "top_k": 3}
_metrics: deque = deque(maxlen=50)

_model = None  # the CrossEncoder, loaded lazily
_model_lock = threading.Lock()  # serialises loading so two requests never load it twice
_loading = False
_load_error: str | None = None


def is_available() -> bool:
    """Whether sentence-transformers is installed (the ``rerank`` extra)."""
    return importlib.util.find_spec("sentence_transformers") is not None


def _load_model():
    global _model, _loading, _load_error
    with _model_lock:
        if _model is None:
            if not is_available():
                raise RerankerUnavailable(
                    "Reranking needs the optional dependencies: uv sync --extra rerank"
                )
            _loading = True
            try:
                from sentence_transformers import CrossEncoder

                _model = CrossEncoder(config.RERANK_MODEL)
                _load_error = None
            except Exception as exc:
                _load_error = f"{type(exc).__name__}: {exc}"
                raise
            finally:
                _loading = False
    return _model


def warmup() -> None:
    """Load the model in the background so the first query does not wait for it."""

    def _run() -> None:
        try:
            _load_model()
        except Exception:
            log.exception("Could not load the reranker model")

    if is_available() and _model is None and not _loading:
        threading.Thread(target=_run, name="reranker-warmup", daemon=True).start()


# ── Public API ───────────────────────────────────────────────────────────────


def get_config() -> dict:
    with _lock:
        cfg = dict(_state)
    cfg.update(
        model=config.RERANK_MODEL,
        available=is_available(),
        loaded=_model is not None,
        loading=_loading,
        error=_load_error,
    )
    return cfg


def set_config(enabled: bool, top_n: int, top_k: int) -> dict:
    with _lock:
        _state["enabled"] = enabled
        _state["top_n"] = top_n
        _state["top_k"] = top_k
    return get_config()


def get_top_n(fallback: int = 3) -> int:
    """
    How many candidates to fetch from pgvector: ``top_n`` when reranking (a wider net for
    the cross-encoder to choose from), otherwise the caller's own ``top_k``.
    """
    with _lock:
        return _state["top_n"] if _state["enabled"] else fallback


def is_enabled() -> bool:
    with _lock:
        return _state["enabled"]


def rerank_with_record(query: str, docs: list[dict]) -> tuple[list[dict], dict | None]:
    """
    Reorder ``docs`` by cross-encoder relevance and keep the best ``top_k``.

    Returns ``(docs, record)`` where ``record`` describes this very call (latency, rank
    changes).  When reranking is disabled it returns ``(docs, None)`` untouched.  Blocking
    and CPU-bound: call it through ``asyncio.to_thread`` from async code.
    """
    with _lock:
        enabled = _state["enabled"]
        top_k = _state["top_k"]

    if not enabled or not docs:
        return docs, None

    model = _load_model()

    t0 = time.perf_counter()
    scores = [float(s) for s in model.predict([(query, d["content"]) for d in docs])]
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    ranked = sorted(zip(scores, docs, strict=True), key=lambda pair: pair[0], reverse=True)
    reranked = [doc for _, doc in ranked[:top_k]]

    return reranked, _record_metric(docs, reranked, scores, latency_ms)


def rerank(query: str, docs: list[dict]) -> list[dict]:
    """Like ``rerank_with_record`` but returns only the documents."""
    return rerank_with_record(query, docs)[0]


# ── Metrics ──────────────────────────────────────────────────────────────────


def _record_metric(
    docs_before: list[dict],
    docs_after: list[dict],
    scores: list[float],
    latency_ms: float,
) -> dict:
    ids_before = [d["id"] for d in docs_before]

    rank_changes = [
        {
            "id": doc["id"],
            "from": ids_before.index(doc["id"]) if doc["id"] in ids_before else -1,
            "to": new_rank,
        }
        for new_rank, doc in enumerate(docs_after)
    ]

    # Deliberately NOT recording the user's question: GET /api/reranker/metrics is
    # unauthenticated and must not leak what people ask.
    record = {
        "ts": time.time(),
        "n_candidates": len(docs_before),
        "n_selected": len(docs_after),
        "latency_ms": latency_ms,
        "scores": [round(s, 4) for s in scores],
        "rank_changes": rank_changes,
    }
    with _lock:
        _metrics.append(record)
    return record


def get_metrics() -> list:
    with _lock:
        return list(_metrics)


def get_summary() -> dict:
    with _lock:
        records = list(_metrics)
    if not records:
        return {}

    avg_latency = round(sum(r["latency_ms"] for r in records) / len(records), 1)

    deltas = [rc["from"] - rc["to"] for r in records for rc in r["rank_changes"] if rc["from"] >= 0]
    avg_delta = round(sum(deltas) / len(deltas), 2) if deltas else 0.0

    return {
        "count": len(records),
        "avg_latency_ms": avg_latency,
        "avg_rank_improvement": avg_delta,
    }
