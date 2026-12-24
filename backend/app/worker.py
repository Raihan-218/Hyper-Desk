"""The background worker. It takes tickets from the queue and drafts replies.

celery -A app.worker worker --pool solo
"""

import uuid
from functools import lru_cache

from celery import signals
from sqlalchemy.orm import Session

from app.db import get_engine
from app.drafting.llm import OllamaModel
from app.drafting.process import process_ticket
from app.logs import log_context, set_up_logs
from app.queue import DRAFT_REPLY, celery_app

# Celery then leaves the logs to us, so they look the same as those of the other processes.
signals.setup_logging.connect(lambda **_: set_up_logs(), weak=False)


@lru_cache
def _model() -> OllamaModel:
    return OllamaModel()


@celery_app.task(name=DRAFT_REPLY)
def draft_reply(ticket_id: str) -> None:
    with log_context(ticket_id=ticket_id), Session(get_engine()) as session:
        process_ticket(session, uuid.UUID(ticket_id), _model())
