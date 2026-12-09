"""
A tiny in-process fake of the Ollama HTTP API.

It exists so the test-suite (and CI) can exercise the *whole* RAG pipeline —
upload -> chunk -> embed -> pgvector -> retrieve -> stream — without a GPU,
without downloading multi-GB models and without a running Ollama daemon.

Two ways to use it:

* In tests, as an ASGI app behind ``httpx.ASGITransport`` (see ``conftest.py``).
* As a standalone server, to try the real app with no Ollama installed::

      uv run uvicorn tests.fake_ollama:app --port 11434

The "embeddings" are hashed bag-of-words vectors, so texts that share words get
a higher cosine similarity.  That is enough to test retrieval *ordering*.
The "LLM" just echoes the beginning of the context it was given.  Both are FAKE:
never use this to judge answer quality.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

DIM = int(os.getenv("EMBEDDING_DIM", "768"))
FAKE_MODELS = ["embeddinggemma:latest", "gemma4:latest"]

app = FastAPI(title="fake-ollama")

# Every request is recorded here so tests can assert on what the app sent.
calls: list[dict] = []


def embed_text(text: str, dim: int = DIM) -> list[float]:
    """Deterministic hashed bag-of-words embedding, L2-normalised."""
    vec = [0.0] * dim
    for token in re.findall(r"\w+", text.lower()):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        vec[int.from_bytes(digest, "big") % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _record(path: str, body: dict) -> None:
    calls.append({"path": path, "body": body})


@app.post("/api/embed")
async def embed(request: Request):
    body = await request.json()
    _record("/api/embed", body)
    inputs = body["input"]
    if isinstance(inputs, str):
        inputs = [inputs]
    return {
        "model": body.get("model", ""),
        "embeddings": [embed_text(t) for t in inputs],
        "total_duration": 1_000_000,
        "load_duration": 0,
        "prompt_eval_count": sum(len(t.split()) for t in inputs),
    }


@app.post("/api/embeddings")
async def embeddings_legacy(request: Request):
    body = await request.json()
    _record("/api/embeddings", body)
    return {"embedding": embed_text(body["prompt"])}


@app.get("/api/tags")
async def tags():
    return {"models": [{"name": m, "model": m} for m in FAKE_MODELS]}


@app.post("/api/chat")
async def chat(request: Request):
    body = await request.json()
    _record("/api/chat", body)

    if body.get("model") not in FAKE_MODELS:
        return JSONResponse(
            {"error": f"model '{body.get('model')}' not found, try pulling it first"},
            status_code=404,
        )

    last_user = next((m["content"] for m in reversed(body["messages"]) if m["role"] == "user"), "")
    answer = "FAKE ANSWER. Context begins: " + last_user[:80].replace("\n", " ")
    words = answer.split(" ")
    stats = {
        "model": body["model"],
        "created_at": "2026-01-01T00:00:00Z",
        "done": True,
        "done_reason": "stop",
        "total_duration": 2_000_000_000,
        "load_duration": 100_000_000,
        "prompt_eval_count": len(last_user.split()),
        "prompt_eval_duration": 500_000_000,
        "eval_count": len(words),
        "eval_duration": 1_000_000_000,
    }

    # Like the real server: `"stream": false` gets one JSON object with the whole answer.
    if body.get("stream") is False:
        return {**stats, "message": {"role": "assistant", "content": answer}}

    async def stream():
        for i, word in enumerate(words):
            await asyncio.sleep(0)
            chunk = {
                "model": body["model"],
                "created_at": "2026-01-01T00:00:00Z",
                "message": {
                    "role": "assistant",
                    "content": word + (" " if i < len(words) - 1 else ""),
                },
                "done": False,
            }
            yield json.dumps(chunk) + "\n"
        yield json.dumps({**stats, "message": {"role": "assistant", "content": ""}}) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


# ── llama.cpp `llama-server` (OpenAI-compatible) ─────────────────────────────


@app.post("/v1/chat/completions")
async def openai_chat(request: Request):
    body = await request.json()
    _record("/v1/chat/completions", body)
    words = ["FAKE", " llama.cpp", " answer"]

    async def stream():
        for w in words:
            yield "data: " + json.dumps({"choices": [{"delta": {"content": w}}]}) + "\n\n"
        final = {
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 42, "completion_tokens": len(words)},
            "timings": {
                "prompt_n": 42,
                "prompt_ms": 120.0,
                "predicted_n": len(words),
                "predicted_ms": 60.0,
            },
        }
        yield "data: " + json.dumps(final) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/health")
async def health():
    return {"status": "ok", "ts": time.time()}
