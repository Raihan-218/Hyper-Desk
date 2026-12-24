from fastapi import FastAPI
from sqlalchemy import text

from app.api import auth, documents, drafts, tickets, webhooks
from app.api.deps import SessionDep

app = FastAPI(title="HyperDesk")
app.include_router(auth.router)
app.include_router(documents.router)
app.include_router(webhooks.router)
app.include_router(tickets.router)
app.include_router(drafts.router)


@app.get("/health", tags=["health"])
def health(session: SessionDep) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    return {"status": "ok"}
