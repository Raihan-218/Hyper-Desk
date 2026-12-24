"""Take one ticket from the queue to a saved draft, or hand it to a person."""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.drafting import prompts
from app.drafting.graph import State, Tools, answer_email
from app.drafting.llm import LanguageModel, Meter, OutOfTokens
from app.models import (
    Citation,
    Direction,
    Draft,
    Message,
    Run,
    RunStatus,
    Ticket,
    TicketStatus,
)
from app.retrieval.search import Hit, search

logger = logging.getLogger(__name__)


def process_ticket(session: Session, ticket_id: uuid.UUID, model: LanguageModel) -> None:
    # One UPDATE both checks and changes the status. If the same ticket is in the queue twice,
    # only one worker gets it.
    ticket = session.scalar(
        update(Ticket)
        .where(Ticket.id == ticket_id, Ticket.status == TicketStatus.new)
        .values(status=TicketStatus.processing)
        .returning(Ticket)
    )
    if ticket is None:
        logger.info("The ticket is gone or already taken")
        return
    run = Run(
        workspace_id=ticket.workspace_id,
        ticket_id=ticket.id,
        status=RunStatus.running,
        model=get_settings().llm_model,
        prompt_version=prompts.VERSION,
    )
    session.add(run)
    body = session.scalar(
        select(Message.body)
        .where(Message.ticket_id == ticket.id, Message.direction == Direction.inbound)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    workspace_id = ticket.workspace_id
    limit_reached = _tokens_today(session, workspace_id) >= get_settings().daily_tokens
    session.commit()

    def find(question: str) -> list[Hit]:
        hits = search(session, workspace_id, question)
        session.commit()  # don't keep a transaction open while the model is writing
        return hits

    meter = Meter(model)
    started = time.monotonic()
    try:
        if limit_reached:
            result = State(handoff="The AI reached its limit for today.")
        else:
            result = answer_email(f"{ticket.subject}\n\n{body}".strip(), Tools(meter, find))
        _save_result(ticket, run, result)
        run.status = RunStatus.done
    except OutOfTokens:
        ticket.status = TicketStatus.needs_human
        ticket.handoff_reason = "This ticket reached its token limit."
        run.status = RunStatus.done
    except Exception as error:  # whatever broke, the ticket must not stay in "processing"
        logger.exception("The ticket failed")
        session.rollback()
        ticket.status = TicketStatus.failed
        run.status = RunStatus.failed
        run.error = f"{type(error).__name__}: {error}"[:2000]
    run.input_tokens = meter.input_tokens
    run.output_tokens = meter.output_tokens
    run.cost_usd = _cost(meter)
    run.duration_ms = round((time.monotonic() - started) * 1000)
    summary = {
        "workspace_id": str(workspace_id),
        "status": ticket.status.value,
        "ms": run.duration_ms,
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cost_usd": float(run.cost_usd),
    }
    session.commit()
    logger.info("The AI finished a ticket", extra=summary)


def _tokens_today(session: Session, workspace_id: uuid.UUID) -> int:
    return session.scalar(
        select(func.coalesce(func.sum(Run.input_tokens + Run.output_tokens), 0)).where(
            Run.workspace_id == workspace_id,
            Run.created_at > datetime.now(UTC) - timedelta(days=1),
        )
    )


def _save_result(ticket: Ticket, run: Run, result: State) -> None:
    ticket.category = result.get("category")
    ticket.priority = result.get("priority")
    if result.get("handoff"):
        ticket.status = TicketStatus.needs_human
        ticket.handoff_reason = result["handoff"]
        return
    ticket.status = TicketStatus.needs_review
    run.draft = Draft(
        workspace_id=ticket.workspace_id,
        body=result["reply"],
        citations=[
            Citation(
                workspace_id=ticket.workspace_id,
                chunk_id=quote.source.chunk_id,
                position=position,
                heading=quote.source.heading,
                quote=quote.text,
            )
            for position, quote in enumerate(result["quotes"])
        ],
    )


def _cost(meter: Meter) -> Decimal:
    settings = get_settings()
    return (
        meter.input_tokens * settings.llm_input_usd_per_million
        + meter.output_tokens * settings.llm_output_usd_per_million
    ) / 1_000_000
