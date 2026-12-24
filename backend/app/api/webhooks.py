"""Receive emails by webhook: for tests, or for an email provider that sends them this way.

Real emails come from Gmail, see app/mail.
"""

import hmac
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from kombu.exceptions import OperationalError
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select

from app.api.deps import SessionDep
from app.config import get_settings
from app.drafting.recover import queue_ticket
from app.mail.inbox import MAX_SUBJECT, MAX_TEXT, IncomingEmail, save_email
from app.models import TicketStatus, Workspace
from app.security import normalize_email

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)


class EmailWebhook(BaseModel):
    message_id: str = Field(min_length=1, max_length=255)
    sender: EmailStr = Field(alias="from")
    to: EmailStr
    subject: str = Field(default="", max_length=MAX_SUBJECT)
    text: str = Field(default="", max_length=MAX_TEXT)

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
def receive_email(email: EmailWebhook, session: SessionDep) -> EmailAccepted:
    workspace_id = session.scalar(
        select(Workspace.id).where(Workspace.support_email == normalize_email(email.to))
    )
    if workspace_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Nobody receives email at this address")

    ticket = save_email(
        session,
        workspace_id,
        IncomingEmail(email.message_id, normalize_email(email.sender), email.subject, email.text),
    )
    if ticket.status == TicketStatus.new:
        # The ticket is committed first. Otherwise a fast worker could look for it too early.
        try:
            queue_ticket(session, ticket)
        except OperationalError as error:
            # The provider will send the email again. That finds this ticket, still new, and
            # queues it then.
            logger.exception("The ticket could not be queued", extra={"ticket_id": str(ticket.id)})
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "The queue is down. Send the email again."
            ) from error
    return EmailAccepted(ticket_id=ticket.id, status=ticket.status)
