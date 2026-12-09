"""Errors raised when a service the app depends on (Ollama, llama.cpp) misbehaves."""

from __future__ import annotations


class BackendError(Exception):
    """A dependency answered with an error.  Surfaces to clients as HTTP 502."""

    status_code = 502


class BackendUnavailable(BackendError):
    """A dependency could not be reached at all.  Surfaces to clients as HTTP 503."""

    status_code = 503
