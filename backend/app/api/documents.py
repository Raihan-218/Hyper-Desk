import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import AdminUser, CurrentUser, SessionDep
from app.models import Chunk, Document
from app.retrieval.ingest import DuplicateDocument, add_document
from app.retrieval.search import Mode, search

router = APIRouter(tags=["documents"])

MAX_BYTES = 5 * 1024 * 1024
# The request is a bit larger than the file in it.
MAX_REQUEST = MAX_BYTES + 100_000


class DocumentResponse(BaseModel):
    id: uuid.UUID
    title: str
    filename: str
    passages: int
    created_at: datetime


class SearchHit(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    heading: str
    text: str


@router.post("/documents", status_code=status.HTTP_201_CREATED, max_body_size=MAX_REQUEST)
def upload_document(
    user: AdminUser, session: SessionDep, file: Annotated[UploadFile, File()]
) -> DocumentResponse:
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The limit is 5 MB.")
    try:
        document = add_document(session, user.workspace_id, file.filename or "", data)
    except DuplicateDocument as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    return DocumentResponse(
        id=document.id,
        title=document.title,
        filename=document.filename,
        passages=len(document.chunks),
        created_at=document.created_at,
    )


@router.get("/documents")
def list_documents(user: CurrentUser, session: SessionDep) -> list[DocumentResponse]:
    rows = session.execute(
        select(Document, func.count(Chunk.id))
        .outerjoin(Chunk)
        .where(Document.workspace_id == user.workspace_id)
        .group_by(Document.id)
        .order_by(Document.created_at.desc())
    )
    return [
        DocumentResponse(
            id=document.id,
            title=document.title,
            filename=document.filename,
            passages=passages,
            created_at=document.created_at,
        )
        for document, passages in rows
    ]


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: uuid.UUID, user: AdminUser, session: SessionDep) -> None:
    document = session.get(Document, document_id)
    # The same answer for "doesn't exist" and "belongs to another company".
    if document is None or document.workspace_id != user.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    session.delete(document)
    session.commit()


@router.get("/search")
def search_documents(
    user: CurrentUser,
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    mode: Mode = "hybrid",
) -> list[SearchHit]:
    hits = search(session, user.workspace_id, q, limit, mode)
    return [SearchHit.model_validate(hit, from_attributes=True) for hit in hits]
