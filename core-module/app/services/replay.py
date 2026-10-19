"""Replay versionado y checkpoints conservadores para progreso heredado."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import QuestionState, RATING_VALUES, ReviewLog, ReviewReplayBase, utcnow
from ..scheduler.base import CardState, Scheduler
from ..scheduler.fsrs import FSRSScheduler

STATE_FIELDS = tuple(CardState.__dataclass_fields__)


class ReplayVersionError(ValueError):
    pass


def read_state(row: QuestionState) -> CardState:
    return CardState(**{name: getattr(row, name) for name in STATE_FIELDS})


def replay_logs(logs, scheduler: Scheduler, state: CardState | None = None) -> CardState:
    state = state or CardState()
    for log in logs:
        # Una nueva versión exige conservar aquí el evaluador anterior.
        if log.scheduler_version != getattr(scheduler, "version", FSRSScheduler.version):
            raise ReplayVersionError("versión histórica de Scheduler no disponible")
        state = scheduler.schedule(state, RATING_VALUES[log.rating], log.reviewed_at)
    return state


def logs_for(session: Session, question_id: str) -> list[ReviewLog]:
    return list(session.scalars(select(ReviewLog).where(
        ReviewLog.question_id == question_id).order_by(ReviewLog.reviewed_at, ReviewLog.id)))


def ensure_legacy_base(session: Session, row: QuestionState, scheduler: Scheduler) -> ReviewReplayBase | None:
    base = session.get(ReviewReplayBase, row.question_id)
    if base is not None:
        return base
    logs = logs_for(session, row.question_id)
    current = read_state(row)
    ordered = replay_logs(logs, scheduler)
    arrival = replay_logs(sorted(logs, key=lambda log: (log.received_at, log.id)), scheduler)
    if current == ordered or current == arrival:
        return None
    # No inventar reseñas desaparecidas ni reemplazar progreso importado.
    cutoff = max([log.reviewed_at for log in logs] + [current.last_review or datetime.min])
    if cutoff == datetime.min:
        cutoff = utcnow()
    values = vars(current).copy()
    for key in ("due", "last_review"):
        values[key] = values[key].isoformat() if values[key] else None
    base = ReviewReplayBase(question_id=row.question_id, state=values, through_at=cutoff,
                            reason="legacy_state_not_reproducible")
    session.add(base)
    session.flush()
    return base


def replay_question(session: Session, question_id: str, scheduler: Scheduler) -> CardState:
    logs = logs_for(session, question_id)
    base = session.get(ReviewReplayBase, question_id)
    if base is None:
        return replay_logs(logs, scheduler)
    values = base.state.copy()
    for key in ("due", "last_review"):
        values[key] = datetime.fromisoformat(values[key]) if values[key] else None
    return replay_logs([log for log in logs if log.reviewed_at > base.through_at],
                       scheduler, CardState(**values))
