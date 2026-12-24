"""The public demo: anybody gets a company of their own, without a password.

main.py only adds this to the app if DEMO is on.
"""

from fastapi import APIRouter, HTTPException, status

from app.api.auth import TokenResponse
from app.api.deps import SessionDep
from app.demo.sandbox import TooManyVisitors, create_sandbox
from app.security import create_access_token

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("", status_code=status.HTTP_201_CREATED)
def open_demo(session: SessionDep) -> TokenResponse:
    try:
        visitor = create_sandbox(session)
    except TooManyVisitors as error:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Many people are trying the demo right now. Please come back in an hour.",
        ) from error
    return TokenResponse(access_token=create_access_token(visitor.id))
