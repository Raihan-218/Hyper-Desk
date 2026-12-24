"""What the API, the worker and the mail process write to their logs.

A ticket passes through all three. Every line about it has the same ticket_id, so searching for
that ID shows its whole story. Lines from the same web request share a request_id.

Never log what a customer wrote, or their address. Logs get copied to places that are less
protected than the database.
"""

import json
import logging
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from types import MappingProxyType

from app.config import get_settings

# Added to every line. Each request and each thread has its own.
_context: ContextVar[Mapping[str, object]] = ContextVar("log", default=MappingProxyType({}))
# What every record has. Anything else was passed as extra={...}. The last two come from uvicorn
# and Celery and only repeat the message.
_STANDARD = {*vars(logging.makeLogRecord({})), "message", "asctime", "color_message", "data"}


def add_log_context(**fields: object) -> None:
    _context.set({**_context.get(), **fields})


@contextmanager
def log_context(**fields: object) -> Iterator[None]:
    token = _context.set({**_context.get(), **fields})
    try:
        yield
    finally:
        _context.reset(token)


def _fields(record: logging.LogRecord) -> dict[str, object]:
    extra = {key: value for key, value in vars(record).items() if key not in _STANDARD}
    return {**_context.get(), **extra}


class TextFormatter(logging.Formatter):
    """For reading in a terminal."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(message)s")

    def formatMessage(self, record: logging.LogRecord) -> str:
        fields = "".join(f" {key}={value}" for key, value in _fields(record).items())
        return super().formatMessage(record) + fields


class JsonFormatter(logging.Formatter):
    """For servers: one JSON object per line, so a log tool can search and count by field."""

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            **_fields(record),
        }
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


def set_up_logs() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if get_settings().log_json else TextFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # uvicorn brings its own handlers. Without this, its lines would look different from ours.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # We log these events ourselves, with more details.
    for name in ("uvicorn.access", "httpx", "celery.app.trace", "celery.worker.strategy"):
        logging.getLogger(name).setLevel(logging.WARNING)
