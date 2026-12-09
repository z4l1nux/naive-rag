import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, db
from .errors import BackendError
from .middleware import BodyLimitMiddleware
from .routes import documents, health, query, settings, upload
from .textutil import clean_text

logging.basicConfig(
    level=config.LOG_LEVEL,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_db()
    log.info("Database ready.")
    try:
        yield
    finally:
        await db.close_db()


app = FastAPI(
    title="naive-rag",
    version=__version__,
    description="A transparent RAG pipeline: pgvector retrieval, reranking, streamed answers.",
    lifespan=lifespan,
)


app.add_middleware(BodyLimitMiddleware)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """
    FastAPI's 422, without the echo of the rejected input.

    The default body repeats what the client sent.  That can be large, and it can be text that is
    not valid UTF-8 (a lone surrogate in a JSON string): the response could then not be encoded
    and the client got a 500 instead of the explanation.  The field, message and type remain.
    """
    errors = [
        {
            "loc": [clean_text(p) if isinstance(p, str) else p for p in e["loc"]],
            "msg": clean_text(str(e["msg"])),
            "type": e["type"],
        }
        for e in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(BackendError)
async def backend_error_handler(request: Request, exc: BackendError):
    """Ollama / llama.cpp trouble becomes a clear 503/502 instead of a bare 500."""
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


app.include_router(documents.router, prefix="/api/documents")
app.include_router(query.router, prefix="/api/query")
app.include_router(upload.router, prefix="/api/upload")
app.include_router(settings.router)
app.include_router(health.router)

# Registered last so it never shadows an API route.
app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="static")
