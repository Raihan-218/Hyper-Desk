"""Give every request an ID and write one line about it into the log."""

import logging
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.logs import add_log_context

logger = logging.getLogger(__name__)


class RequestLog:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:12]
        # Not undone at the end, because uvicorn logs a crash after we are done. It can't leak into
        # other requests, because each one runs in its own task.
        add_log_context(request_id=request_id)
        started = time.perf_counter()
        status = 500  # if the app crashes before it answers

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                # Somebody who reports a problem can send us this ID.
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_id)
        finally:
            # A hosting provider asks for /health every few seconds. That is only news if it fails.
            if scope["path"] != "/health" or status != 200:
                # Without the part after the "?", because a search question can be private.
                logger.info(
                    "%s %s",
                    scope["method"],
                    scope["path"],
                    extra={
                        "status": status,
                        "ms": round((time.perf_counter() - started) * 1000),
                    },
                )
