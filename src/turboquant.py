"""
turboquant.py — the "KV-cache lab": request tuning profiles + a KV-memory estimator.

Read this before trusting any number the UI shows
-------------------------------------------------
**Nothing in this module quantizes a KV cache.**

* The three *profiles* (``off`` / ``standard`` / ``aggressive``) only change the
  ``num_ctx`` and ``num_batch`` options sent to Ollama with each request.  They bound
  the context window and the prompt-processing batch size; they do not change numeric
  precision.  (Ollama may reload the model when these options change between requests,
  which shows up in ``load_ms``.)
* Real KV-cache quantization is a *server* setting: ``OLLAMA_KV_CACHE_TYPE`` (with flash
  attention enabled) for Ollama, or ``--cache-type-k`` / ``--cache-type-v`` for
  llama-server.  See docs/turboquant.md.
* The *memory figures* are an estimate computed from a formula (``_kv_bytes``).  They assume
  the cache type declared in ``KV_CACHE_TYPE`` — the app cannot see how the server was
  started — and each record also carries a what-if for other precisions, including 3.5 bits,
  the rate at which the TurboQuant paper (Zandieh et al., ICLR 2026, arXiv:2504.19874)
  reports quality-neutral results.  This module does NOT implement the TurboQuant algorithm.

State is in-memory and process-wide; it resets when the app restarts.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Literal

from . import config

Mode = Literal["off", "standard", "aggressive"]

# Ollama request options per profile.  Empty = use Ollama's defaults.
PROFILES: dict[str, dict] = {
    "off": {},
    "standard": {"num_ctx": 4096, "num_batch": 256},
    "aggressive": {"num_ctx": 4096, "num_batch": 512},
}

# Bytes stored per cached K/V value.  ggml's block formats keep one fp16 scale per 32
# values: q8_0 = 32 x int8 + 2 B = 34 B / 32 values; q4_0 = 16 B + 2 B = 18 B / 32 values.
# "tq35" is a what-if only (3.5 bits / 8) — it is not something a server here can run.
BYTES_PER_VALUE: dict[str, float] = {
    "f16": 2.0,
    "q8_0": 34 / 32,
    "q4_0": 18 / 32,
    "tq35": 3.5 / 8,
}

# The cache types a server can actually be started with (what KV_CACHE_TYPE may be).
SERVER_CACHE_TYPES = ("f16", "q8_0", "q4_0")

if config.KV_CACHE_TYPE not in SERVER_CACHE_TYPES:
    raise RuntimeError(
        f"KV_CACHE_TYPE must be one of {SERVER_CACHE_TYPES}, got {config.KV_CACHE_TYPE!r}"
    )

_lock = threading.Lock()
_state: dict = {"enabled": False, "mode": "off"}
_metrics: deque = deque(maxlen=50)  # ring buffer: bounded memory


def _kv_bytes(tokens: int, bytes_per_value: float) -> int:
    """
    KV-cache size for ``tokens`` of context:

        tokens x 2 (K and V) x hidden_dim x layers x bytes_per_value

    ``hidden_dim`` is the per-layer K (or V) width = head_dim x kv_heads; the defaults
    describe Gemma 3 12B (256 x 8 = 2048, 48 layers).  It ignores sliding-window layers,
    so it is an upper bound for models that use them.  Override with KV_HIDDEN_DIM / KV_LAYERS.
    """
    return int(tokens * 2 * config.KV_HIDDEN_DIM * config.KV_LAYERS * bytes_per_value)


# ── Public API ───────────────────────────────────────────────────────────────


def get_config() -> dict:
    with _lock:
        return dict(_state)


def set_config(enabled: bool, mode: str) -> dict:
    if mode not in PROFILES:
        raise ValueError(f"mode must be one of {tuple(PROFILES)}, got {mode!r}")
    with _lock:
        _state["enabled"] = enabled
        _state["mode"] = mode if enabled else "off"
        return dict(_state)


def get_options() -> dict:
    """Ollama ``options`` for the active profile; empty when the lab is off."""
    return snapshot()[1]


def snapshot() -> tuple[str, dict]:
    """
    The active profile's name and its Ollama ``options``, read together.

    A question takes this once, so the metric it produces is filed under the profile that was
    really applied even if the UI switches profile while it is being answered.
    """
    with _lock:
        mode = _state["mode"]
    return mode, dict(PROFILES[mode])


def record_metric(ollama_data: dict, mode_snapshot: str) -> dict:
    """
    Compute and store one metric record, and return it.

    ``ollama_data`` is a plain dict with Ollama-style timing fields (nanoseconds):
    total_duration, load_duration, prompt_eval_count, prompt_eval_duration, eval_count,
    eval_duration.  The llama.cpp backend fills the same shape.
    """
    prompt_tokens = ollama_data.get("prompt_eval_count", 0) or 0
    gen_tokens = ollama_data.get("eval_count", 0) or 0
    total_tokens = prompt_tokens + gen_tokens

    total_ns = ollama_data.get("total_duration", 0) or 0
    load_ns = ollama_data.get("load_duration", 0) or 0
    prompt_eval_ns = ollama_data.get("prompt_eval_duration", 0) or 0
    eval_ns = ollama_data.get("eval_duration", 0) or 0

    tokens_per_sec = (gen_tokens / (eval_ns / 1e9)) if eval_ns > 0 else 0.0

    cache_type = config.KV_CACHE_TYPE
    kv_bytes = _kv_bytes(total_tokens, BYTES_PER_VALUE[cache_type])
    kv_bytes_fp16 = _kv_bytes(total_tokens, BYTES_PER_VALUE["f16"])
    reduction = 1.0 - (kv_bytes / kv_bytes_fp16) if kv_bytes_fp16 > 0 else 0.0

    record = {
        "ts": time.time(),
        "mode": mode_snapshot,
        "prompt_tokens": prompt_tokens,
        "gen_tokens": gen_tokens,
        "total_tokens": total_tokens,
        "total_ms": round(total_ns / 1e6, 1),
        "load_ms": round(load_ns / 1e6, 1),
        "prompt_eval_ms": round(prompt_eval_ns / 1e6, 1),
        "eval_ms": round(eval_ns / 1e6, 1),
        "tokens_per_sec": round(tokens_per_sec, 2),
        # Estimates (formula), for the cache type declared in KV_CACHE_TYPE:
        "kv_cache_type": cache_type,
        "kv_bytes": kv_bytes,
        "kv_bytes_fp16": kv_bytes_fp16,
        "memory_reduction": round(reduction * 100, 1),
        # What-if: the same request at other precisions.
        "whatif_kv_bytes": {
            name: _kv_bytes(total_tokens, bpv) for name, bpv in BYTES_PER_VALUE.items()
        },
    }

    with _lock:
        _metrics.append(record)
    return record


def get_metrics() -> list:
    with _lock:
        return list(_metrics)


def get_summary() -> dict:
    """Per-profile averages over the stored records."""
    with _lock:
        records = list(_metrics)

    def avg(values: list) -> float:
        return round(sum(values) / len(values), 2) if values else 0.0

    def summarise(recs: list) -> dict | None:
        if not recs:
            return None
        return {
            "count": len(recs),
            "avg_total_ms": avg([r["total_ms"] for r in recs]),
            "avg_tokens_per_sec": avg([r["tokens_per_sec"] for r in recs]),
            "avg_memory_reduction": avg([r["memory_reduction"] for r in recs]),
            "avg_kv_bytes": avg([r["kv_bytes"] for r in recs]),
            "avg_kv_bytes_fp16": avg([r["kv_bytes_fp16"] for r in recs]),
        }

    return {mode: summarise([r for r in records if r["mode"] == mode]) for mode in PROFILES}
