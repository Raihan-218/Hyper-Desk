"""Add a document: read it, split it, embed it, save it."""

import hashlib
import re
import uuid
from pathlib import PurePath

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Chunk, Document
from app.retrieval import embedding
from app.retrieval.chunking import split_document
from app.retrieval.extract import MARKDOWN, extract_text

# Characters, about 20 printed pages. Embedding this much takes around 10 seconds on a laptop, and
# the upload waits for it. Raise the limit once a background worker does the embedding.
MAX_TEXT = 60_000


class DuplicateDocument(ValueError):
    pass


def add_document(session: Session, workspace_id: uuid.UUID, filename: str, data: bytes) -> Document:
    """Raise ValueError with a readable message if the file can't be used."""
    content_hash = hashlib.sha256(data).hexdigest()
    if session.scalar(
        select(Document.id).where(
            Document.workspace_id == workspace_id, Document.content_hash == content_hash
        )
    ):
        raise DuplicateDocument("This file has already been uploaded.")

    text = extract_text(filename, data)
    if len(text) > MAX_TEXT:
        raise ValueError(f"This document is too long. The limit is {MAX_TEXT:,} characters.")

    path = PurePath(filename)
    markdown = path.suffix.lower() in MARKDOWN
    first_heading = re.match(r"#\s+(.+)", text) if markdown else None
    title = (first_heading[1].strip() if first_heading else path.stem)[:200]

    passages = split_document(title, text, markdown)
    if not passages:
        raise ValueError("This document only has headings.")
    # The headings are embedded with the text, because they often hold the key word.
    vectors = embedding.embed_passages([f"{p.heading}\n{p.text}" for p in passages])

    document = Document(
        workspace_id=workspace_id, title=title, filename=path.name[:255], content_hash=content_hash
    )
    document.chunks = [
        Chunk(
            workspace_id=workspace_id,
            position=position,
            heading=passage.heading,
            text=passage.text,
            embedding=vector,
        )
        for position, (passage, vector) in enumerate(zip(passages, vectors, strict=True))
    ]
    session.add(document)
    try:
        session.commit()
    except IntegrityError as error:  # the same file was uploaded twice at the same moment
        session.rollback()
        raise DuplicateDocument("This file has already been uploaded.") from error
    return document
