"""Send approved replies.

Approving a draft writes a row into the outbox in the same transaction. So no approved draft gets
lost, and no email goes out without an approval. This file sends those rows.

    pending -> sending -> sent
       ^          |-----> failed   Gmail refused it, or too many attempts
       +--retry---+-----> unsure   it may have been sent, so only a person may try again
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.mail.gmail import MaybeSent, NotSent
from app.models import (
    Direction,
    Draft,
    DraftStatus,
    Message,
    OutboxEmail,
    OutboxStatus,
    Ticket,
    TicketStatus,
    Workspace,
)

logger = logging.getLogger(__name__)

# How long to wait after each failed attempt. After the last one a person has to look at it.
WAITS = [timedelta(minutes=minutes) for minutes in (1, 5, 30, 120, 480)]
# Sending takes seconds. If a row is still "sending" after this, the process was stopped.
MAX_SENDING = timedelta(minutes=10)
UNSURE = "The connection broke while sending. The customer may already have this email."


class Mailbox(Protocol):
    """What sending needs: Gmail, or the one in demo/mailbox.py that throws emails away."""

    address: str

    def send(self, email: EmailMessage) -> None: ...


def send_due(session: Session, mailbox: Mailbox, workspaces: list[Workspace]) -> None:
    _give_up_on_interrupted(session)
    workspace_ids = [workspace.id for workspace in workspaces]
    while (row := _claim(session, workspace_ids)) is not None:
        _send(session, mailbox, row)


def _claim(session: Session, workspace_ids: list[uuid.UUID]) -> OutboxEmail | None:
    """Mark the next due row as "sending" before anything is sent.

    skip_locked lets two mail processes run at once without ever taking the same row.
    """
    now = datetime.now(UTC)
    row = session.scalar(
        select(OutboxEmail)
        .join(Draft)
        .where(
            OutboxEmail.workspace_id.in_(workspace_ids),
            OutboxEmail.status == OutboxStatus.pending,
            OutboxEmail.next_attempt_at <= now,
            # Only approved drafts get a row. This checks it once more.
            Draft.status == DraftStatus.approved,
        )
        .order_by(OutboxEmail.next_attempt_at)
        .limit(1)
        .with_for_update(skip_locked=True, of=OutboxEmail)
    )
    if row is not None:
        row.status = OutboxStatus.sending
        row.attempts += 1
        row.next_attempt_at = now + MAX_SENDING
    session.commit()
    return row


def _send(session: Session, mailbox: Mailbox, row: OutboxEmail) -> None:
    about = {"ticket_id": str(row.ticket_id), "attempt": row.attempts}
    try:
        email = _write(session, mailbox, row)
        session.commit()  # don't keep a transaction open while Gmail answers
        mailbox.send(email)
    except (NotSent, ValueError) as problem:  # ValueError: a header that no email may have
        # Without the reason, because it can contain the customer's address. The ticket shows it.
        logger.warning("The reply was not sent", extra=about)
        row.error = str(problem)
        if getattr(problem, "can_retry", False) and row.attempts <= len(WAITS):
            row.status = OutboxStatus.pending
            row.next_attempt_at = datetime.now(UTC) + WAITS[row.attempts - 1]
        else:
            row.status = OutboxStatus.failed
            row.ticket.status = TicketStatus.failed
    except Exception as problem:  # MaybeSent, or a surprise after which nobody can be sure
        if not isinstance(problem, MaybeSent):
            logger.exception("Sending failed in an unexpected way", extra=about)
        logger.warning("The reply may have been sent, a person has to check", extra=about)
        row.error = UNSURE
        row.status = OutboxStatus.unsure
        row.ticket.status = TicketStatus.failed
    else:
        mark_sent(session, row)
        logger.info("The reply was sent", extra=about)
    session.commit()


def mark_sent(session: Session, row: OutboxEmail) -> None:
    workspace = session.get_one(Workspace, row.workspace_id)
    row.status = OutboxStatus.sent
    row.sent_at = datetime.now(UTC)
    row.error = None
    row.ticket.status = TicketStatus.sent
    session.add(
        Message(
            workspace_id=row.workspace_id,
            ticket_id=row.ticket_id,
            direction=Direction.outbound,
            body=row.draft.final_body,
            provider_message_id=message_id_of(row, workspace),
        )
    )


def message_id_of(row: OutboxEmail, workspace: Workspace) -> str:
    # Always the same for the same row, so a mailbox can recognise a copy.
    return f"<{row.id}@{workspace.support_email.partition('@')[2]}>"


def _write(session: Session, mailbox: Mailbox, row: OutboxEmail) -> EmailMessage:
    ticket = row.ticket
    workspace = session.get_one(Workspace, row.workspace_id)
    question = session.scalar(
        select(Message.provider_message_id)
        .where(Message.ticket_id == ticket.id, Message.direction == Direction.inbound)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    subject = " ".join(ticket.subject.split())  # a line break would start a new header
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}".strip()

    email = EmailMessage()
    email["From"] = _named(workspace.name, mailbox.address)
    # Gmail replaces a From address that it doesn't know. This brings answers to the right place.
    email["Reply-To"] = workspace.support_email
    email["To"] = ticket.customer_email
    email["Subject"] = subject
    email["Message-ID"] = message_id_of(row, workspace)
    if question and question.startswith("<") and question.isascii() and " " not in question:
        # These put the reply under the customer's email in their mailbox.
        email["In-Reply-To"] = question
        email["References"] = question
    email.set_content(row.draft.final_body)
    return email


def _named(name: str, address: str) -> str:
    safe = " ".join(name.split()).replace("\\", "").replace('"', "")
    return f'"{safe}" <{address}>'


def _give_up_on_interrupted(session: Session) -> None:
    """The process stopped while sending. Nobody can know whether the email went out."""
    ticket_ids = session.scalars(
        update(OutboxEmail)
        .where(
            OutboxEmail.status == OutboxStatus.sending,
            OutboxEmail.next_attempt_at < datetime.now(UTC),
        )
        .values(status=OutboxStatus.unsure, error=UNSURE)
        .returning(OutboxEmail.ticket_id)
    ).all()
    session.execute(
        update(Ticket).where(Ticket.id.in_(ticket_ids)).values(status=TicketStatus.failed)
    )
    session.commit()
