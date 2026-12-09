import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, db
from .errors import BackendError
from .routes import documents, health, query, settings, upload

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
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
