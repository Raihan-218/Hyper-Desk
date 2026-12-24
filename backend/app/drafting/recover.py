"""Bring back tickets that got stuck because the worker, Redis or the model was down."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import Session

from app.models import OutboxEmail, Run, RunStatus, Ticket, TicketStatus
from app.queue import enqueue_ticket

logger = logging.getLogger(__name__)

# After this many failed runs, a person has to press "Try again".
MAX_RUNS = 3
RETRY_AFTER = timedelta(minutes=1)
# No run takes this long. If one is still running, the worker was stopped.
MAX_RUN = timedelta(minutes=30)
# If a queued ticket is still new after this, the queue may have lost it. A second copy is
# harmless, because process_ticket takes each ticket only once.
QUEUE_AGAIN_AFTER = timedelta(minutes=30)


def requeue_tickets(session: Session) -> None:
    """Raise kombu.exceptions.OperationalError if Redis can't be reached."""
    now = datetime.now(UTC)
    _fail_interrupted_runs(session, now)
    _retry_failed_tickets(session, now)
    waiting = session.scalars(
        select(Ticket)
        .where(
            Ticket.status == TicketStatus.new,
            or_(Ticket.queued_at.is_(None), Ticket.queued_at < now - QUEUE_AGAIN_AFTER),
        )
        .order_by(Ticket.created_at)
    ).all()
    for ticket in waiting:
        queue_ticket(session, ticket)


def queue_ticket(session: Session, ticket: Ticket) -> None:
    enqueue_ticket(ticket.id)
    ticket.queued_at = datetime.now(UTC)
    session.commit()
    logger.info("Ticket queued", extra={"ticket_id": str(ticket.id)})


def _fail_interrupted_runs(session: Session, now: datetime) -> None:
    ticket_ids = session.scalars(
        update(Run)
        .where(Run.status == RunStatus.running, Run.created_at < now - MAX_RUN)
        .values(status=RunStatus.failed, error="The worker was stopped during this run.")
        .returning(Run.ticket_id)
    ).all()
    session.execute(
        update(Ticket)
        .where(Ticket.id.in_(ticket_ids), Ticket.status == TicketStatus.processing)
        .values(status=TicketStatus.failed)
    )
    session.commit()


def _retry_failed_tickets(session: Session, now: datetime) -> None:
    runs = select(func.count()).where(Run.ticket_id == Ticket.id).scalar_subquery()
    last_run = select(func.max(Run.created_at)).where(Run.ticket_id == Ticket.id).scalar_subquery()
    session.execute(
        update(Ticket)
        .where(
            Ticket.status == TicketStatus.failed,
            # A ticket in the outbox has its draft. Sending has its own retries.
            ~exists().where(OutboxEmail.ticket_id == Ticket.id),
            runs < MAX_RUNS,
            last_run < now - RETRY_AFTER,
        )
        .values(status=TicketStatus.new, queued_at=None)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.expire_all()
