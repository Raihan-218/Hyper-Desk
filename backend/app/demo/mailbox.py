"""The demo's mailbox. It takes every approved reply and throws it away."""

import logging
from email.message import EmailMessage
from threading import Event

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.mail.outbox import send_due
from app.models import OutboxEmail, OutboxStatus, Workspace

logger = logging.getLogger(__name__)

ROUND_SECONDS = 3


class PretendMailbox:
    address = "voltbay@example.com"

    def send(self, email: EmailMessage) -> None:
        """Do nothing. The demo has no code and no password for sending a real email."""


def send_waiting(session: Session) -> None:
    """Take approved replies through the same steps as on a real server, see mail/outbox.py."""
    workspaces = session.scalars(
        select(Workspace)
        .join(OutboxEmail, OutboxEmail.workspace_id == Workspace.id)
        .where(Workspace.expires_at.is_not(None), OutboxEmail.status == OutboxStatus.pending)
        .distinct()
    ).all()
    if workspaces:
        send_due(session, PretendMailbox(), workspaces)


def pretend_to_send(stop: Event) -> None:
    while not stop.wait(ROUND_SECONDS):
        try:
            with Session(get_engine()) as session:
                send_waiting(session)
        except Exception:  # the database is restarting, for example
            logger.exception("This round failed. The next one tries again.")
