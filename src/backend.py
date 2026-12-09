"""
backend.py — which engine writes the answer: Ollama or a llama.cpp server.

* ``ollama``   — the Ollama chat API (default, zero setup).
* ``llamacpp`` — a ``llama-server`` speaking the OpenAI-compatible API.  KV-cache
  quantization there is real, but it is configured when the server starts
  (``--cache-type-k`` / ``--cache-type-v``), not per request.

Embeddings ALWAYS go through Ollama, whichever backend is selected.
State is in-memory and process-wide; it resets when the app restarts.
"""

from __future__ import annotations

import threading
from typing import Literal, get_args

Backend = Literal["ollama", "llamacpp"]
BACKENDS: tuple[str, ...] = get_args(Backend)

_lock = threading.Lock()
_state: dict = {"backend": "ollama"}


def get_config() -> dict:
    with _lock:
        return dict(_state)


def set_config(backend: str) -> dict:
    if backend not in BACKENDS:
        raise ValueError(f"backend must be one of {BACKENDS}, got {backend!r}")
    with _lock:
        _state["backend"] = backend
        return dict(_state)
