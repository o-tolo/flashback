"""Reseñas por lotes, idempotentes (decisión 21) + mapeo MCQ→FSRS (decisión 23)
y racha contra la zona horaria del usuario (decisión 22)."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import QuestionState, ReviewLog, RATING_VALUES, utcnow
from ..scheduler.base import CardState, Scheduler


def map_rating(correct: bool, elapsed_ms: int, settings: Settings) -> str:
    if not correct:
        return "again"
    if elapsed_ms > settings.fsrs_slow_ms:
        return "hard"
    if elapsed_ms < settings.fsrs_fast_ms:
        return "easy"
    return "good"


@dataclass
class ReviewOutcome:
    review_id: str
    status: str  # "applied" | "duplicate" | "unknown_question"


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return dt


def apply_reviews(
    session: Session, items: list[dict], scheduler: Scheduler, settings: Settings
) -> list[ReviewOutcome]:
    outcomes: list[ReviewOutcome] = []
    for item in items:
        review_id = str(UUID(str(item["id"])))
        if session.get(ReviewLog, review_id) is not None:
            outcomes.append(ReviewOutcome(review_id, "duplicate"))
            continue
        state_row = session.get(QuestionState, item["question_id"])
        if state_row is None:
            outcomes.append(ReviewOutcome(review_id, "unknown_question"))
            continue

        rating = map_rating(bool(item["correct"]), int(item["elapsed_ms"]), settings)
        reviewed_at = _to_naive_utc(item["reviewed_at"])
        session.add(ReviewLog(
            id=review_id,
            question_id=item["question_id"],
            rating=rating,
            correct=bool(item["correct"]),
            elapsed_ms=int(item["elapsed_ms"]),
            reviewed_at=reviewed_at,
            received_at=utcnow(),
        ))
        new_state = scheduler.schedule(
            CardState(
                stability=state_row.stability,
                difficulty=state_row.difficulty,
                due=state_row.due,
                state=state_row.state,
                reps=state_row.reps,
                lapses=state_row.lapses,
                last_review=state_row.last_review,
            ),
            RATING_VALUES[rating],
            reviewed_at,
        )
        state_row.stability = new_state.stability
        state_row.difficulty = new_state.difficulty
        state_row.due = new_state.due
        state_row.state = new_state.state
        state_row.reps = new_state.reps
        state_row.lapses = new_state.lapses
        state_row.last_review = new_state.last_review
        outcomes.append(ReviewOutcome(review_id, "applied"))
    session.commit()
    return outcomes


def current_streak(session: Session, settings: Settings) -> int:
    """Días locales consecutivos con >=1 reseña, contando hoy (o ayer si hoy aún no)."""
    tz = ZoneInfo(settings.user_timezone)
    rows = session.execute(select(ReviewLog.reviewed_at)).scalars().all()
    local_dates = {
        dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).date() for dt in rows
    }
    if not local_dates:
        return 0
    today = datetime.now(tz).date()
    day = today if today in local_dates else today - timedelta(days=1)
    if day not in local_dates:
        return 0
    streak = 0
    while day in local_dates:
        streak += 1
        day -= timedelta(days=1)
    return streak
