"""Estadísticas sobre datos confirmados del Core."""

from datetime import date, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_session, get_settings
from ..mobile_dto import DailyUsageDTO
from ..security import require_role
from ..services.stats import overview

router = APIRouter(tags=["stats"], dependencies=[Depends(require_role("review"))])


class CoverageCounts(BaseModel):
    total_chunks: int
    covered_chunks: int
    uncovered_chunks: int
    ratio: float


class Counts(BaseModel):
    active: int
    suspended: int
    stale: int
    reviewable: int
    new: int
    due: int
    reviews_today: int
    questions_reviewed_today: int
    states: dict[str, int]
    coverage: CoverageCounts


class CourseCounts(Counts):
    id: int
    slug: str
    group_id: int


class GroupCounts(Counts):
    id: int
    name: str
    enabled: bool


class OverviewResponse(BaseModel):
    calculated_at: datetime
    local_date: date
    timezone: str
    global_counts: Counts = Field(alias="global")
    courses: list[CourseCounts]
    groups: list[GroupCounts]
    daily_usage: DailyUsageDTO


@router.get("/stats/overview", response_model=OverviewResponse)
def get_overview(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN"))
    return overview(session, settings)
