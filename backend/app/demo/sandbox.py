"""A company of their own for every visitor of the demo.

Visitors can't see or change what others do, because the app keeps companies apart anyway. The
content is what the AI really answered to some emails (tickets.json), and the passages that these
drafts cite (documents.json). evals/record_demo.py makes both files.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    Chunk,
    Citation,
    Direction,
    Document,
    Draft,
    Message,
    OutboxEmail,
    Role,
    Run,
    RunStatus,
    Ticket,
    User,
    Workspace,
)

LIFETIME = timedelta(hours=24)
# Nobody has to sign in for a sandbox, so this stops a script from filling the database.
MAX_PER_HOUR = 60


class TooManyVisitors(Exception):
    pass


@lru_cache
def _load(name: str) -> list[dict[str, Any]]:
    return json.loads((Path(__file__).parent / name).read_text(encoding="utf-8"))


def create_sandbox(session: Session) -> User:
    now = datetime.now(UTC)
    # Deleting a company deletes everything that belongs to it.
    session.execute(delete(Workspace).where(Workspace.expires_at < now))
    an_hour_ago = now - timedelta(hours=1)
    recent = select(func.count()).where(Workspace.expires_at > an_hour_ago + LIFETIME)
    if session.scalar(recent) >= MAX_PER_HOUR:
        raise TooManyVisitors

    name = uuid.uuid4().hex[:8]
    visitor = User(
        workspace=Workspace(
            name=f"Voltbay demo {name}",
            support_email=f"support+{name}@voltbay.example.com",
            expires_at=now + LIFETIME,
        ),
        email=f"visitor-{name}@voltbay.example.com",
        password_hash="!",  # not a valid hash, so no password fits
        role=Role.agent,
    )
    session.add(visitor)
    session.flush()
    documents = [_document(visitor.workspace_id, saved) for saved in _load("documents.json")]
    session.add_all(documents)
    session.flush()
    chunk_ids = {chunk.heading: chunk.id for document in documents for chunk in document.chunks}
    for saved in _load("tickets.json"):
        session.add(_ticket(visitor.workspace_id, saved, chunk_ids, now))
    session.commit()
    return visitor


def _document(workspace_id: uuid.UUID, saved: dict[str, Any]) -> Document:
    chunks = [Chunk(workspace_id=workspace_id, **chunk) for chunk in saved["chunks"]]
    return Document(workspace_id=workspace_id, chunks=chunks, **saved["document"])


def _ticket(
    workspace_id: uuid.UUID, saved: dict[str, Any], chunk_ids: dict[str, uuid.UUID], now: datetime
) -> Ticket:
    arrived = now - timedelta(minutes=saved["minutes_ago"])
    answered = arrived + timedelta(minutes=4)
    own = {"workspace_id": workspace_id}

    def message(direction: Direction, body: str, at: datetime) -> Message:
        message_id = f"<{uuid.uuid4()}@example.com>"
        return Message(
            direction=direction, body=body, provider_message_id=message_id, created_at=at, **own
        )

    ticket = Ticket(created_at=arrived, queued_at=arrived, **saved["ticket"], **own)
    ticket.messages = [message(Direction.inbound, saved["text"], arrived)]
    ticket.runs = [Run(created_at=arrived, status=RunStatus.done, **saved["run"], **own)]
    if not saved["draft"]:
        return ticket
    draft = Draft(created_at=arrived, **saved["draft"], **own)
    draft.citations = [
        Citation(position=position, chunk_id=chunk_ids[quote["heading"]], **quote, **own)
        for position, quote in enumerate(saved["citations"])
    ]
    ticket.runs[0].draft = draft
    if saved["delivery"]:
        ticket.delivery = OutboxEmail(draft=draft, attempts=1, **saved["delivery"], **own)
        if ticket.delivery.status == "sent":
            ticket.delivery.sent_at = answered
            ticket.messages.append(message(Direction.outbound, draft.body, answered))
    return ticket
