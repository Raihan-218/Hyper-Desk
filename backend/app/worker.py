"""The background worker. It takes tickets from the queue and drafts replies.

celery -A app.worker worker --pool solo
"""

import uuid
from functools import lru_cache

from sqlalchemy.orm import Session

from app.db import get_engine
from app.drafting.llm import OllamaModel
from app.drafting.process import process_ticket
from app.queue import DRAFT_REPLY, celery_app


@lru_cache
def _model() -> OllamaModel:
    return OllamaModel()


@celery_app.task(name=DRAFT_REPLY)
def draft_reply(ticket_id: str) -> None:
    with Session(get_engine()) as session:
        process_ticket(session, uuid.UUID(ticket_id), _model())
