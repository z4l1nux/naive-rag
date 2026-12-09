import asyncio

from fastapi import APIRouter, Response

from .. import __version__, backend, config, db, embeddings
from ..textutil import redact_url

router = APIRouter(prefix="/api")


def _with_tag(model: str) -> str:
    return model if ":" in model else f"{model}:latest"


async def _check_ollama() -> dict:
    """Is Ollama reachable, and are the models this app needs pulled?"""
    try:
        listing = await asyncio.wait_for(embeddings.client.list(), timeout=3)
    except Exception:
        return {
            "ok": False,
            "host": redact_url(config.OLLAMA_HOST),
            "missing_models": [],
            "message": embeddings.unavailable_message(),
        }

    installed = {_with_tag(m.model) for m in listing.models if m.model}
    required = [config.EMBED_MODEL]
    if backend.get_config()["backend"] == "ollama":
        required.append(config.TEXT_MODEL)
    missing = [m for m in required if _with_tag(m) not in installed]

    message = None
    if missing:
        message = "Missing models. Run: " + "; ".join(f"ollama pull {m}" for m in missing)
    return {
        "ok": not missing,
        "host": redact_url(config.OLLAMA_HOST),
        "missing_models": missing,
        "message": message,
    }


@router.get("/health")
async def health(response: Response):
    """
    Liveness + dependency check.

    Returns 503 only when the *database* is down (that is what a container healthcheck
    should care about).  An unreachable Ollama is reported in the body as ``degraded`` so
    the UI can explain what to fix without the container being restarted for it.
    """
    database_ok = await db.ping()
    ollama = await _check_ollama()
    if not database_ok:
        response.status_code = 503
    return {
        "status": "ok" if database_ok and ollama["ok"] else "degraded",
        "version": __version__,
        "database": {"ok": database_ok},
        "ollama": ollama,
    }
