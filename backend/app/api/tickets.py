import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api.deps import CurrentUser, SessionDep
from app.models import Category, Direction, DraftStatus, Priority, RunStatus, Ticket, TicketStatus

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


class TicketDetail(TicketSummary):
    messages: list[MessageResponse]
    runs: list[RunResponse]


@router.get("")
def list_tickets(
    user: CurrentUser,
    session: SessionDep,
    status: TicketStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TicketSummary]:
    query = select(Ticket).where(Ticket.workspace_id == user.workspace_id)
    if status:
        query = query.where(Ticket.status == status)
    query = query.order_by(Ticket.created_at.desc(), Ticket.id).limit(limit).offset(offset)
    return [TicketSummary.model_validate(ticket) for ticket in session.scalars(query)]


@router.get("/{ticket_id}")
def read_ticket(ticket_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> TicketDetail:
    ticket = session.get(Ticket, ticket_id)
    # The same answer for "doesn't exist" and "belongs to another company".
    if ticket is None or ticket.workspace_id != user.workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ticket not found")
    return TicketDetail.model_validate(ticket)
