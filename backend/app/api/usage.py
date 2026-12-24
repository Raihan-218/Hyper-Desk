"""What the AI did and what it cost. Every number comes from the runs and drafts in the database."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.config import get_settings
from app.models import Draft, DraftStatus, Run, RunStatus

router = APIRouter(tags=["usage"])

PERIODS = [1, 7, 30]  # days


class Period(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    days: int
    runs: int  # one per email, and one more for each retry
    approved: int
    edited: int  # approved with changes
    rejected: int
    waiting: int
    handed_over: int  # the AI gave the email to a person
    failed: int
    tokens: int
    cost_usd: float
    ms: float | None  # the middle value


class UsageResponse(BaseModel):
    periods: list[Period]
    daily_tokens: int


@router.get("/usage")
def usage(user: CurrentUser, session: SessionDep) -> UsageResponse:
    approved = Draft.status == DraftStatus.approved
    changed = Draft.edited_body.is_not(None)
    numbers = (
        select(
            func.count().label("runs"),
            func.count().filter(approved, ~changed).label("approved"),
            func.count().filter(approved, changed).label("edited"),
            func.count().filter(Draft.status == DraftStatus.rejected).label("rejected"),
            func.count().filter(Draft.status == DraftStatus.pending).label("waiting"),
            func.count()
            .filter(Run.status == RunStatus.done, Draft.id.is_(None))
            .label("handed_over"),
            func.count().filter(Run.status == RunStatus.failed).label("failed"),
            func.coalesce(func.sum(Run.input_tokens + Run.output_tokens), 0).label("tokens"),
            func.coalesce(func.sum(Run.cost_usd), 0).label("cost_usd"),
            func.percentile_cont(0.5).within_group(Run.duration_ms).label("ms"),
        )
        .select_from(Run)
        .outerjoin(Draft)
        .where(Run.workspace_id == user.workspace_id)
    )
    now = datetime.now(UTC)
    periods = []
    for days in PERIODS:
        row = session.execute(numbers.where(Run.created_at > now - timedelta(days=days))).one()
        periods.append(Period(days=days, **row._mapping))
    return UsageResponse(periods=periods, daily_tokens=get_settings().daily_tokens)
