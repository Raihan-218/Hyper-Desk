from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, demo, documents, drafts, health, tickets, usage, webhooks
from app.api.middleware import RequestLog
from app.config import get_settings
from app.demo.mailbox import pretend_to_send
from app.logs import set_up_logs


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    stop = Event()
    if get_settings().demo:
        # A free server has no room for a separate mail process.
        Thread(target=pretend_to_send, args=[stop], daemon=True).start()
    yield
    stop.set()


def create_app() -> FastAPI:
    settings = get_settings()
    # FastAPI reads a whole request before it checks the login, so without a limit anybody could
    # fill the memory. Uploads have their own, larger limit.
    app = FastAPI(title="HyperDesk", lifespan=lifespan, max_body_size=1_000_000)
    app.add_middleware(RequestLog)
    if settings.web_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[settings.web_origin],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )
    parts = [health, auth, tickets, drafts, usage]
    # The demo is open to everybody, so it only offers what its page needs. Search is not part of
    # it, because the embedding model needs more memory than a free server has.
    parts += [demo] if settings.demo else [documents, webhooks]
    for part in parts:
        app.include_router(part.router)
    return app


set_up_logs()
app = create_app()
