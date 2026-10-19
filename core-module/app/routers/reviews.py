"""Reseñas por lotes (rol review) y racha (decisiones 21, 22, 23)."""

from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StrictBool, StrictInt, field_validator
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.reviews import apply_reviews
from ..services.stats import streak_summary
from ..services.replay import ReplayVersionError

router = APIRouter(tags=["reviews"])


class ReviewItem(BaseModel):
    id: UUID  # UUID generado por el cliente
    question_id: UUID
    correct: StrictBool
    elapsed_ms: StrictInt = Field(ge=0, le=86_400_000)
    reviewed_at: AwareDatetime

    @field_validator("reviewed_at", mode="before")
    @classmethod
    def explicit_datetime(cls, value):
        if isinstance(value, str):
            # Pydantic también acepta Unix timestamps; el contrato exige ISO con zona.
            try:
                return datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("reviewed_at requiere fecha ISO 8601 con zona") from exc
        if not isinstance(value, datetime):
            raise ValueError("reviewed_at requiere fecha ISO 8601 con zona")
        return value

    @field_validator("reviewed_at")
    @classmethod
    def valid_instant(cls, value):
        value = value.astimezone(timezone.utc)
        if value < datetime(2000, 1, 1, tzinfo=timezone.utc) or value > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("reviewed_at fuera del intervalo admitido (2000–ahora + 5 minutos)")
        return value


class ReviewBatch(BaseModel):
    reviews: list[ReviewItem] = Field(min_length=1, max_length=500)


class ReviewOutcomeDTO(BaseModel):
    review_id: str
    status: Literal["applied", "duplicate", "unknown_question", "conflict"]
    acknowledged: bool
    retryable: bool
    reason: str | None


class ReviewResponse(BaseModel):
    outcomes: list[ReviewOutcomeDTO]


class StreakResponse(BaseModel):
    streak: int
    active_days_streak: int
    timezone: str
    goal: int
    today_reviews: int
    goal_met_today: bool
    local_date: date
    calculated_at: datetime


@router.post("/reviews", response_model=ReviewResponse, dependencies=[Depends(require_role("review"))],
             responses={409: {"description": "Versión histórica del planificador no disponible; lote no confirmado"},
                        503: {"description": "Lote no confirmado; reintentar todos los UUID"}})
def post_reviews(
    body: ReviewBatch,
    session: Session = Depends(get_session),
    scheduler: Scheduler = Depends(get_scheduler),
    settings: Settings = Depends(get_settings),
):
    try:
        outcomes = apply_reviews(
            session, [r.model_dump() for r in body.reviews], scheduler, settings
        )
    except OperationalError as exc:
        session.rollback()
        raise HTTPException(503, {"code": "storage_unavailable", "retryable": True},
                            headers={"Retry-After": "1"}) from exc
    except ReplayVersionError as exc:
        session.rollback()
        raise HTTPException(409, {"code": "scheduler_version_unavailable", "retryable": False}) from exc
    return {"outcomes": [vars(o) for o in outcomes]}


@router.get("/stats/streak", response_model=StreakResponse, dependencies=[Depends(require_role("review"))])
def get_streak(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    from sqlalchemy import text
    session.execute(text("BEGIN"))
    return streak_summary(session, settings)
