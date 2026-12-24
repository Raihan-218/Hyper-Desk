from fastapi import FastAPI
from sqlalchemy import text

from app.api import auth, documents
from app.api.deps import SessionDep

app = FastAPI(title="HyperDesk")
app.include_router(auth.router)
app.include_router(documents.router)


@app.get("/health", tags=["health"])
def health(session: SessionDep) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    return {"status": "ok"}
