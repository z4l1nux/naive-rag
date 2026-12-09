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

import contextlib
import importlib.util
import logging
import threading
import time
from collections import deque
from typing import NamedTuple

from . import config

log = logging.getLogger(__name__)


class RerankerUnavailable(RuntimeError):
    """Reranking cannot run: the optional dependencies are missing or the model failed to load."""


class Plan(NamedTuple):
    """The reranker settings as they were at one instant, so one question sees one version."""

    enabled: bool
    top_n: int  # candidates to fetch from pgvector
    top_k: int  # candidates that survive the cross-encoder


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
            if _load_error is not None:
                # It failed before (offline, bad model name...): say so at once instead of trying
                # a download again on every single question.  warmup() clears this to retry.
                raise RerankerUnavailable(_load_error)
            _loading = True
            try:
                from sentence_transformers import CrossEncoder

                _model = CrossEncoder(config.RERANK_MODEL)
            except Exception as exc:
                # The raw exception can carry file paths or URLs: log it, show only its type.
                log.exception("Could not load the reranker model %s", config.RERANK_MODEL)
                _load_error = (
                    f"The reranking model '{config.RERANK_MODEL}' could not be loaded "
                    f"({type(exc).__name__}). Check the network connection and the server logs, "
                    "then switch reranking off and on again to retry."
                )
                raise RerankerUnavailable(_load_error) from exc
            finally:
                _loading = False
    return _model


def warmup() -> None:
    """
    Load the model in the background so the first query does not wait for it.

    Also the way to retry after a failed load: switching reranking on calls this again.
    ``loading`` is true from the moment this returns, so a status request that follows at once
    (the UI's) already sees it.
    """
    global _load_error, _loading

    def _run() -> None:
        global _loading
        try:
            # A failure is already logged, and kept in _load_error for the UI to show.
            with contextlib.suppress(RerankerUnavailable):
                _load_model()
        finally:
            _loading = False

    if is_available() and _model is None and not _loading:
        _load_error = None
        _loading = True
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


def get_plan() -> Plan:
    """
    Read the settings once.  A question uses one plan from retrieval to reranking, even if the
    UI changes the settings half-way (otherwise it could fetch 3 candidates and be asked to
    pick the best 10 of them, or fetch 10 and skip the cross-encoder).
    """
    with _lock:
        return Plan(_state["enabled"], _state["top_n"], _state["top_k"])


def is_enabled() -> bool:
    with _lock:
        return _state["enabled"]


def rerank_with_record(
    query: str, docs: list[dict], plan: Plan | None = None
) -> tuple[list[dict], dict | None]:
    """
    Reorder ``docs`` by cross-encoder relevance and keep the best ``plan.top_k``.

    Returns ``(docs, record)`` where ``record`` describes this very call (latency, rank
    changes).  When reranking is disabled it returns ``(docs, None)`` untouched.  Blocking
    and CPU-bound: call it through ``asyncio.to_thread`` from async code.  ``plan`` defaults
    to the settings as they are right now.
    """
    plan = plan or get_plan()
    top_k = plan.top_k

    if not plan.enabled or not docs:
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
