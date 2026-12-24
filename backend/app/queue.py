"""The queue between the API and the worker.

The API only needs this file. The code that does the work is in worker.py.
"""

import uuid

from celery import Celery

from app.config import get_settings

DRAFT_REPLY = "draft_reply"

celery_app = Celery("hyperdesk", broker=get_settings().redis_url)
celery_app.conf.update(
    # Results are saved in PostgreSQL, so Celery doesn't have to keep them.
    task_ignore_result=True,
    # Take one ticket at a time. The others stay in the queue, where another worker can take them.
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"socket_connect_timeout": 3, "socket_timeout": 3},
)


def enqueue_ticket(ticket_id: uuid.UUID) -> None:
    """Raise kombu.exceptions.OperationalError if Redis can't be reached."""
    celery_app.send_task(DRAFT_REPLY, args=[str(ticket_id)], retry=False)
