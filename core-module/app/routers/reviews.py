"""Reseñas por lotes (rol review) y racha (decisiones 21, 22, 23)."""

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.reviews import apply_reviews, current_streak

router = APIRouter(tags=["reviews"])


class ReviewItem(BaseModel):
    id: str  # UUID generado por el cliente
    question_id: str
    correct: bool
    elapsed_ms: int
    reviewed_at: datetime


class ReviewBatch(BaseModel):
    reviews: list[ReviewItem]


@router.post("/reviews", dependencies=[Depends(require_role("review"))])
def post_reviews(
    body: ReviewBatch,
    session: Session = Depends(get_session),
    scheduler: Scheduler = Depends(get_scheduler),
    settings: Settings = Depends(get_settings),
):
    outcomes = apply_reviews(
        session, [r.model_dump() for r in body.reviews], scheduler, settings
    )
    return {"outcomes": [vars(o) for o in outcomes]}


@router.get("/stats/streak", dependencies=[Depends(require_role("review"))])
def get_streak(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    return {"streak": current_streak(session, settings), "timezone": settings.user_timezone}
