import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, SessionDep
from app.mail.outbox import mark_sent
from app.models import (
    Category,
    Direction,
    DraftStatus,
    OutboxStatus,
    Priority,
    RunStatus,
    Ticket,
    TicketStatus,
    User,
)

router = APIRouter(prefix="/tickets", tags=["tickets"])


class FromRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TicketSummary(FromRow):
    id: uuid.UUID
    customer_email: str
    subject: str
    category: Category | None
    priority: Priority | None
    status: TicketStatus
    handoff_reason: str | None
    created_at: datetime


class MessageResponse(FromRow):
    direction: Direction
    body: str
    created_at: datetime


class CitationResponse(FromRow):
    chunk_id: uuid.UUID | None
    heading: str
    quote: str


class DraftResponse(FromRow):
    id: uuid.UUID
    body: str
    edited_body: str | None
    status: DraftStatus
    reviewer_email: str | None
    citations: list[CitationResponse]


class RunResponse(FromRow):
    status: RunStatus
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int | None
    error: str | None
    created_at: datetime
    draft: DraftResponse | None


class DeliveryResponse(FromRow):
    status: OutboxStatus
    attempts: int
    next_attempt_at: datetime
    error: str | None
    sent_at: datetime | None


class TicketDetail(TicketSummary):
    messages: list[MessageResponse]
    runs: list[RunResponse]
    delivery: DeliveryResponse | None


@router.get("")
def list_tickets(
    user: CurrentUser,
    session: SessionDep,
    status: Annotated[list[TicketStatus], Query()] = [],  # noqa: B006, FastAPI copies it
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TicketSummary]:
    query = select(Ticket).where(Ticket.workspace_id == user.workspace_id)
    if status:
        query = query.where(Ticket.status.in_(status))
    query = query.order_by(Ticket.created_at.desc(), Ticket.id).limit(limit).offset(offset)
    return [TicketSummary.model_validate(ticket) for ticket in session.scalars(query)]


@router.get("/{ticket_id}")
def read_ticket(ticket_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> TicketDetail:
    return TicketDetail.model_validate(_find(session, ticket_id, user))


@router.post("/{ticket_id}/retry")
def retry(ticket_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> TicketDetail:
    """Try a failed ticket again: sending, if its reply was approved, and drafting otherwise."""
    ticket = _find(session, ticket_id, user, lock=True)
    if ticket.status != TicketStatus.failed:
        raise HTTPException(status.HTTP_409_CONFLICT, "This ticket has not failed")
    if ticket.delivery:
        ticket.delivery.status = OutboxStatus.pending
        ticket.delivery.attempts = 0
        ticket.delivery.next_attempt_at = datetime.now(UTC)
        ticket.delivery.error = None
        ticket.status = TicketStatus.approved
    else:
        ticket.status = TicketStatus.new
        ticket.queued_at = None  # the mail process puts it into the queue
    session.commit()
    return TicketDetail.model_validate(ticket)


@router.post("/{ticket_id}/mark-sent")
def mark_as_sent(ticket_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> TicketDetail:
    """A person looked into the mailbox and found the email that we were unsure about."""
    ticket = _find(session, ticket_id, user, lock=True)
    if ticket.delivery is None or ticket.delivery.status != OutboxStatus.unsure:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no doubt about this email")
    mark_sent(session, ticket.delivery)
    session.commit()
    return TicketDetail.model_validate(ticket)


def _find(session: Session, ticket_id: uuid.UUID, user: User, lock: bool = False) -> Ticket:
    # The lock makes a second click wait, so it sees what the first one changed.
    ticket = session.get(Ticket, ticket_id, with_for_update=lock or None)
    # The same answer for "doesn't exist" and "belongs to another company".
    if ticket is None or ticket.workspace_id != user.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ticket not found")
    return ticket
