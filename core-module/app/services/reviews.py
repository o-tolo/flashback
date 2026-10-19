"""Reseñas por lotes, idempotentes (decisión 21) + mapeo MCQ→FSRS (decisión 23)
y racha contra la zona horaria del usuario (decisión 22)."""

from dataclasses import dataclass
from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import QuestionState, ReviewLog, RATING_VALUES, utcnow
from ..scheduler.base import CardState, Scheduler
from .replay import ensure_legacy_base, replay_question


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
    status: str  # "applied" | "duplicate" | "unknown_question" | "conflict"
    acknowledged: bool = True
    retryable: bool = False
    reason: str | None = None


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return dt


def apply_reviews(
    session: Session, items: list[dict], scheduler: Scheduler, settings: Settings
) -> list[ReviewOutcome]:
    session.execute(text("BEGIN IMMEDIATE"))
    outcomes: list[ReviewOutcome] = []
    affected = set()
    seen = {}
    for item in items:
        review_id = str(UUID(str(item["id"])))
        question_id = str(item["question_id"])
        reviewed_at = _to_naive_utc(item["reviewed_at"])
        existing = session.get(ReviewLog, review_id)
        if existing is not None:
            identical = (existing.question_id == question_id and existing.correct == item["correct"]
                         and existing.elapsed_ms == item["elapsed_ms"] and existing.reviewed_at == reviewed_at)
            outcomes.append(ReviewOutcome(review_id, "duplicate" if identical else "conflict",
                                          acknowledged=identical,
                                          reason=None if identical else "uuid_payload_mismatch"))
            continue
        payload = (question_id, item["correct"], item["elapsed_ms"], reviewed_at)
        if review_id in seen and seen[review_id] != payload:
            outcomes.append(ReviewOutcome(review_id, "conflict", acknowledged=False,
                                          reason="uuid_payload_mismatch"))
            continue
        seen[review_id] = payload
        state_row = session.get(QuestionState, question_id)
        if state_row is None:
            outcomes.append(ReviewOutcome(review_id, "unknown_question"))
            continue

        if question_id not in affected:
            base = ensure_legacy_base(session, state_row, scheduler)
        else:
            from ..models import ReviewReplayBase
            base = session.get(ReviewReplayBase, question_id)
        if base is not None and reviewed_at <= base.through_at:
            outcomes.append(ReviewOutcome(review_id, "conflict", acknowledged=False,
                                          reason="legacy_before_checkpoint"))
            continue

        rating = map_rating(bool(item["correct"]), int(item["elapsed_ms"]), settings)
        session.add(ReviewLog(
            id=review_id,
            question_id=question_id,
            rating=rating,
            correct=bool(item["correct"]),
            elapsed_ms=int(item["elapsed_ms"]),
            reviewed_at=reviewed_at,
            received_at=utcnow(),
            scheduler_version=getattr(scheduler, "version", "bitacora-fsrs-5-v1"),
        ))
        # El flush hace visible este UUID incluso con autoflush=False.
        session.flush()
        affected.add(question_id)
        outcomes.append(ReviewOutcome(review_id, "applied"))
    for question_id in sorted(affected):
        state_row = session.get(QuestionState, question_id)
        for key, value in vars(replay_question(session, question_id, scheduler)).items():
            setattr(state_row, key, value)
    session.commit()
    return outcomes


def current_streak(session: Session, settings: Settings, *, goal=None, now=None) -> int:
    """Días que cumplen la meta; hoy incompleto mantiene la racha de ayer."""
    tz = ZoneInfo(settings.user_timezone)
    rows = session.execute(select(ReviewLog.reviewed_at)).scalars().all()
    counts = Counter(
        dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).date() for dt in rows
    )
    threshold = settings.daily_review_goal if goal is None else goal
    local_dates = {day for day, count in counts.items() if count >= threshold}
    if not local_dates:
        return 0
    today = (now.astimezone(tz) if now else datetime.now(tz)).date()
    day = today if today in local_dates else today - timedelta(days=1)
    if day not in local_dates:
        return 0
    streak = 0
    while day in local_dates:
        streak += 1
        day -= timedelta(days=1)
    return streak
