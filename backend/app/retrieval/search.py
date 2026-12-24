"""Find the passages that best match a question.

Results are ranked by meaning, so "send it back" finds "Returns". Vectors are weaker at telling
similar codes apart, such as VB-4021 and VB-4022, so a passage that contains the exact code
from the question goes first.
"""

import re
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.models import Chunk, Document
from app.retrieval import embedding

Mode = Literal["hybrid", "vector"]

_WORD = re.compile(r"\w+(?:-\w+)*")


@dataclass(frozen=True)
class Hit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    heading: str
    text: str


def find_codes(question: str) -> list[str]:
    """Words that mix letters and digits: error codes, model numbers, ratings such as IP67."""
    return [
        word
        for word in _WORD.findall(question)
        if re.search(r"\d", word) and re.search(r"[^\W\d_]", word)
    ]


def search(
    session: Session, workspace_id: uuid.UUID, question: str, limit: int = 5, mode: Mode = "hybrid"
) -> list[Hit]:
    order: list[ColumnElement] = []
    codes = find_codes(question) if mode == "hybrid" else []
    if codes:
        matches = (
            Chunk.search_vector.op("@@")(func.plainto_tsquery("english", code)) for code in codes
        )
        order.append(or_(*matches).desc())
    # There is no vector index on purpose. The workspace filter leaves few enough rows to compare
    # them all, which is exact. An approximate index could miss results when it is filtered.
    order.append(Chunk.embedding.cosine_distance(embedding.embed_query(question)))

    rows = session.execute(
        select(Chunk.id, Chunk.document_id, Document.title, Chunk.heading, Chunk.text)
        .join(Document)
        .where(Chunk.workspace_id == workspace_id)
        .order_by(*order)
        .limit(limit)
    )
    return [Hit(*row) for row in rows]
