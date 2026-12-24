"""A person approves or rejects a draft. This is the only code that can approve one."""

import logging
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, SessionDep
from app.api.tickets import TicketDetail
from app.models import Draft, DraftStatus, OutboxEmail, Run, Ticket, TicketStatus, User

router = APIRouter(prefix="/drafts", tags=["drafts"])
logger = logging.getLogger(__name__)


class Review(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def remove_nul(cls, value: object) -> object:
        # PostgreSQL can't store NUL characters.
        return value.replace("\x00", "") if isinstance(value, str) else value


class Approval(Review):
    # The exact text the reviewer saw and approved, with or without changes.
    body: str = Field(min_length=1, max_length=10_000)


class Rejection(Review):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/{draft_id}/approve")
def approve(
    draft_id: uuid.UUID, approval: Approval, user: CurrentUser, session: SessionDep
) -> TicketDetail:
    draft, ticket = _decide(session, draft_id, user, DraftStatus.approved)
    if approval.body != draft.body:
        draft.edited_body = approval.body
    ticket.status = TicketStatus.approved
    # Saved together with the approval, so neither can exist without the other. The mail process
    # sends it, see mail/outbox.py.
    ticket.delivery = OutboxEmail(
        workspace_id=user.workspace_id, draft=draft, next_attempt_at=datetime.now(UTC)
    )
    about = {"ticket_id": str(ticket.id), "user_id": str(user.id)}
    session.commit()
    logger.info("Draft approved", extra=about)
    return TicketDetail.model_validate(ticket)


@router.post("/{draft_id}/reject")
def reject(
    draft_id: uuid.UUID, rejection: Rejection, user: CurrentUser, session: SessionDep
) -> TicketDetail:
    _, ticket = _decide(session, draft_id, user, DraftStatus.rejected)
    ticket.status = TicketStatus.needs_human
    ticket.handoff_reason = f"The draft was rejected: {rejection.reason}"
    about = {"ticket_id": str(ticket.id), "user_id": str(user.id)}
    session.commit()
    logger.info("Draft rejected", extra=about)
    return TicketDetail.model_validate(ticket)


def _decide(
    session: Session, draft_id: uuid.UUID, user: User, decision: DraftStatus
) -> tuple[Draft, Ticket]:
    # One UPDATE both checks and changes the status. If two people decide at the same moment, the
    # second one gets a 409 instead of overwriting the first.
    draft = session.scalar(
        update(Draft)
        .where(
            Draft.id == draft_id,
            Draft.workspace_id == user.workspace_id,
            Draft.status == DraftStatus.pending,
        )
        .values(status=decision, reviewer_id=user.id)
        .returning(Draft)
    )
    if draft is None:
        exists = session.scalar(
            select(Draft.id).where(Draft.id == draft_id, Draft.workspace_id == user.workspace_id)
        )
        if exists:
            raise HTTPException(status.HTTP_409_CONFLICT, "Someone already reviewed this draft")
        # The same answer for "doesn't exist" and "belongs to another company".
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Draft not found")
    ticket = session.scalars(select(Ticket).join(Run).where(Run.id == draft.run_id)).one()
    return draft, ticket
