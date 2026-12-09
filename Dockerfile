# syntax=docker/dockerfile:1

# ── Stage 1: build the virtual environment ───────────────────────────────────
FROM python:3.12-slim AS builder

# uv comes from its official image; the tag is pinned so builds are repeatable.
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# The cross-encoder reranker pulls in PyTorch (CPU build, see pyproject.toml).
# Build with `--build-arg WITH_RERANK=0` for a much smaller image without it;
# the reranker toggle in the UI then reports that the extra is not installed.
ARG WITH_RERANK=1

# Only pyproject.toml and uv.lock are needed here, so this layer is rebuilt
# only when the dependencies change, not on every source edit.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    if [ "$WITH_RERANK" = "1" ]; then EXTRA="--extra rerank"; else EXTRA=""; fi; \
    uv sync --frozen --no-dev $EXTRA

# ── Stage 2: runtime image (no uv, no build caches) ──────────────────────────
FROM python:3.12-slim

LABEL org.opencontainers.image.title="naive-rag" \
      org.opencontainers.image.description="A transparent RAG lab: FastAPI + pgvector + Ollama" \
      org.opencontainers.image.source="https://github.com/z4l1nux/naive-rag" \
      org.opencontainers.image.licenses="MIT"

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=3001 \
    HF_HOME=/home/app/.cache/huggingface

# Run as an unprivileged user.  It needs to write in exactly one place: the Hugging Face
# cache, where the reranker model is downloaded the first time it is enabled.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app \
            --shell /usr/sbin/nologin app \
 && mkdir -p "$HF_HOME" \
 && chown -R app:app /home/app

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY src/ ./src/
COPY public/ ./public/
# The application code stays read-only for the app user, so precompile it now.
RUN python -m compileall -q src

USER app
EXPOSE 3001

# Healthy = the app is up and PostgreSQL answers (/api/health returns 503 otherwise).
# An unreachable Ollama is only reported in the response body, never a restart reason.
# Python is used because the slim image ships without curl.
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '3001'), timeout=4)"]

# `exec` makes uvicorn PID 1, so `docker stop` reaches it and shuts down gracefully.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port ${PORT:-3001}"]
