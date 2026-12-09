from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from .. import config
from ..rag import rag_stream
from ..textutil import clean_text

router = APIRouter()


class QueryIn(BaseModel):
    question: str = Field(max_length=config.MAX_QUESTION_CHARS)
    topK: int = Field(default=3, ge=1, le=config.MAX_TOP_K)

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = clean_text(value).strip()
        if not value:
            raise ValueError("question must not be empty")
        return value


@router.post("")
async def query(body: QueryIn):
    return StreamingResponse(
        rag_stream(body.question, body.topK),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # tell nginx not to buffer the stream
        },
    )
