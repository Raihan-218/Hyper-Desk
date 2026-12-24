"""Receive emails. Step 6 connects a real email provider; until then you send test emails here."""

import hmac
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from kombu.exceptions import OperationalError
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import SessionDep
from app.config import get_settings
from app.models import Direction, Message, Ticket, TicketStatus, Workspace
from app.queue import enqueue_ticket
from app.security import normalize_email

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)


class IncomingEmail(BaseModel):
    message_id: str = Field(min_length=1, max_length=255)
    sender: EmailStr = Field(alias="from")
    to: EmailStr
    subject: str = Field(default="", max_length=1000)
    text: str = Field(default="", max_length=50_000)

    @field_validator("message_id", "subject", "text", mode="before")
    @classmethod
    def remove_nul(cls, value: object) -> object:
        # PostgreSQL can't store NUL characters.
        return value.replace("\x00", "") if isinstance(value, str) else value


class EmailAccepted(BaseModel):
    ticket_id: uuid.UUID
    status: TicketStatus


def check_secret(x_webhook_secret: Annotated[str, Header()] = "") -> None:
    # compare_digest takes equally long for every wrong secret, so timing reveals nothing.
    if not hmac.compare_digest(x_webhook_secret.encode(), get_settings().webhook_secret.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong webhook secret")


@router.post("/email", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(check_secret)])
def receive_email(email: IncomingEmail, session: SessionDep) -> EmailAccepted:
    workspace_id = session.scalar(
        select(Workspace.id).where(Workspace.support_email == normalize_email(email.to))
    )
    if workspace_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nobody receives email at this address")

    ticket = _save(session, workspace_id, email)
    if ticket.status == TicketStatus.new:
        # The ticket is committed first. Otherwise a fast worker could look for it too early.
        try:
            enqueue_ticket(ticket.id)
        except OperationalError as error:
            # The provider will send the email again. That finds this ticket, still new, and
            # queues it then.
            logger.exception("Ticket %s could not be queued", ticket.id)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "The queue is down. Send the email again."
            ) from error
    return EmailAccepted(ticket_id=ticket.id, status=ticket.status)


def _save(session: Session, workspace_id: uuid.UUID, email: IncomingEmail) -> Ticket:
    """Save the email as a new ticket, or return the ticket it already has."""
    message = Message(
        workspace_id=workspace_id,
        direction=Direction.inbound,
        body=email.text,
        provider_message_id=email.message_id,
    )
    ticket = Ticket(
        workspace_id=workspace_id,
        customer_email=normalize_email(email.sender),
        subject=email.subject,
        messages=[message],
    )
    session.add(ticket)
    try:
        session.commit()
    except IntegrityError:  # this message ID is already saved, so the webhook was sent twice
        session.rollback()
        return session.scalars(
            select(Ticket)
            .join(Message)
            .where(
                Message.workspace_id == workspace_id,
                Message.provider_message_id == email.message_id,
            )
        ).one()
    return ticket
