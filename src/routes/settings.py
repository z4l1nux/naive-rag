"""Runtime settings: KV-cache lab, generation backend and reranker.

All of these are process-wide, in-memory switches (they reset on restart).  That is fine
for a single-user lab; a multi-user deployment would keep them per user or per request.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from .. import backend, config, reranker, turboquant
from ..textutil import redact_url

router = APIRouter(prefix="/api")


# ── KV-cache lab ─────────────────────────────────────────────────────────────


class TurboQuantConfigIn(BaseModel):
    enabled: bool
    mode: turboquant.Mode


@router.get("/turboquant/config")
async def tq_get_config():
    """Current profile: ``{"enabled": bool, "mode": "off" | "standard" | "aggressive"}``."""
    return turboquant.get_config()


@router.post("/turboquant/config")
async def tq_set_config(req: TurboQuantConfigIn):
    """Enable/disable the lab and pick a request-tuning profile."""
    return turboquant.set_config(req.enabled, req.mode)


@router.get("/turboquant/metrics")
async def tq_get_metrics():
    """The last 50 inference records plus per-profile averages."""
    return {"records": turboquant.get_metrics(), "summary": turboquant.get_summary()}


# ── Generation backend ───────────────────────────────────────────────────────


class BackendConfigIn(BaseModel):
    backend: backend.Backend


def _backend_payload(cfg: dict) -> dict:
    return {
        **cfg,
        "llamacpp_host": redact_url(config.LLAMACPP_HOST),
        "llamacpp_model": config.LLAMACPP_MODEL,
    }


@router.get("/backend/config")
async def backend_get_config():
    return _backend_payload(backend.get_config())


@router.post("/backend/config")
async def backend_set_config(req: BackendConfigIn):
    return _backend_payload(backend.set_config(req.backend))


# ── Reranker ─────────────────────────────────────────────────────────────────


class RerankerConfigIn(BaseModel):
    enabled: bool
    top_n: int = Field(default=10, ge=2, le=config.MAX_RERANK_TOP_N)
    top_k: int = Field(default=3, ge=1, le=config.MAX_TOP_K)

    @model_validator(mode="after")
    def top_n_exceeds_top_k(self):
        if self.top_n <= self.top_k:
            raise ValueError("top_n must be greater than top_k")
        return self


@router.get("/reranker/config")
async def reranker_get_config():
    return reranker.get_config()


@router.post("/reranker/config")
async def reranker_set_config(req: RerankerConfigIn):
    if req.enabled and not reranker.is_available():
        raise HTTPException(
            status_code=422,
            detail="Reranking needs the optional dependencies: uv sync --extra rerank",
        )
    cfg = reranker.set_config(req.enabled, req.top_n, req.top_k)
    if req.enabled:
        reranker.warmup()  # download/load the model now, not during the first question
        cfg = reranker.get_config()
    return cfg


@router.get("/reranker/metrics")
async def reranker_get_metrics():
    """The last 50 reranking records plus an aggregate summary."""
    return {"records": reranker.get_metrics(), "summary": reranker.get_summary()}
