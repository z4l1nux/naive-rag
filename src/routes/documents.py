from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from .. import config, db
from ..embeddings import embed_documents
from ..textutil import clean_text

router = APIRouter()


class DocumentIn(BaseModel):
    content: str = Field(max_length=config.MAX_DOCUMENT_CHARS)

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = clean_text(value).strip()
        if not value:
            raise ValueError("content must not be empty")
        return value


@router.get("")
async def get_documents():
    return await db.list_documents()


@router.post("", status_code=201)
async def create_document(body: DocumentIn):
    (embedding,) = await embed_documents([body.content])
    return await db.insert_document(body.content, embedding)


@router.delete("/{doc_id}", status_code=204)
async def remove_document(doc_id: int):
    if not await db.delete_document(doc_id):
        raise HTTPException(status_code=404, detail="Document not found.")


# ── File groups ──────────────────────────────────────────────────────────────


@router.get("/files")
async def get_files():
    return await db.list_files()


@router.delete("/files/{filename}")
async def remove_file(filename: str):
    count = await db.delete_file(filename)
    if count == 0:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"deleted": count}
