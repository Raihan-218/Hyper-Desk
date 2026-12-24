"""Turn an incoming email into a ticket. The same email never makes a second ticket."""

import logging
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.models import Direction, Message, Ticket, Workspace

if TYPE_CHECKING:
    from app.mail.gmail import Gmail

logger = logging.getLogger(__name__)

MAX_SUBJECT = 1000
MAX_TEXT = 50_000


@dataclass(frozen=True)
class IncomingEmail:
    message_id: str
    sender: str
    subject: str
    text: str


def save_email(session: Session, workspace_id: uuid.UUID, email: IncomingEmail) -> Ticket:
    """Save the email as a new ticket, or return the ticket it already has."""
    message = Message(
        workspace_id=workspace_id,
        direction=Direction.inbound,
        body=email.text,
        provider_message_id=email.message_id,
    )
    ticket = Ticket(
        workspace_id=workspace_id,
        customer_email=email.sender,
        subject=email.subject,
        messages=[message],
    )
    session.add(ticket)
    try:
        session.commit()
    except IntegrityError:  # this message ID is already saved, so the email came twice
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


def receive(session: Session, gmail: "Gmail", workspaces: list[Workspace]) -> None:
    """Save every new email. The tickets are queued by requeue_tickets in drafting/recover.py."""
    for workspace in workspaces:
        workspace_id, support_email = workspace.id, workspace.support_email
        session.commit()  # don't keep a transaction open while Gmail answers

        def known(message_ids: list[str], workspace_id: uuid.UUID = workspace_id) -> set[str]:
            rows = session.scalars(
                select(Message.provider_message_id).where(
                    Message.workspace_id == workspace_id,
                    Message.provider_message_id.in_(message_ids),
                )
            )
            ids = set(rows)
            session.commit()
            return ids

        for email in gmail.new_emails(support_email, known):
            try:
                ticket = save_email(session, workspace_id, email)
                logger.info("Email saved", extra={"ticket_id": str(ticket.id)})
            except DataError:  # one odd email must not block the ones after it
                session.rollback()
                logger.exception("Email %s can't be saved", email.message_id)
