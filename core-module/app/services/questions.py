"""Alta atómica y reparación idempotente del estado de repaso."""

import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Document, DocumentChunk, Question, QuestionState, RATING_VALUES, ReviewLog
from ..scheduler.base import CardState, Scheduler


def review_state_is_valid(state) -> bool:
    if state is None:
        return False
    get = state.get if isinstance(state, dict) else lambda key: getattr(state, key)
    return (get("state") in ("new", "learning", "review", "relearning")
            and get("reps") >= 0 and 0 <= get("lapses") <= get("reps")
            and math.isfinite(get("stability")) and get("stability") >= 0
            and math.isfinite(get("difficulty")) and 0 <= get("difficulty") <= 10)


def create_reviewable_question(session: Session, **values) -> Question:
    question = Question(**values)
    question.state = QuestionState(**vars(CardState()))
    session.add(question)
    session.flush()
    return question


def question_document(session: Session, question: Question) -> Document | None:
    if question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        return chunk.document if chunk is not None else None
    return session.get(Document, question.source_document_id) if question.source_document_id is not None else None


def question_source_is_current(session: Session, question: Question) -> bool:
    document = question_document(session, question)
    if document is None or document.deleted_at is not None or document.course_id != question.course_id:
        return False
    if question.source_document_id is not None and question.source_document_id != document.id:
        return False
    if question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        return chunk is not None and chunk.retired_at is None
    return True


def questions_missing_state(session: Session) -> list[Question]:
    session.flush()
    history = select(ReviewLog.id).where(ReviewLog.question_id == Question.id).exists()
    return list(session.scalars(select(Question).where(
        ~select(QuestionState.question_id).where(QuestionState.question_id == Question.id).exists(),
        or_(Question.status == "active", history),
    ).order_by(Question.id)))


def repair_question_states(session: Session, scheduler: Scheduler,
                           question_ids: list[str] | None = None) -> int:
    missing = [question for question in questions_missing_state(session)
               if question_ids is None or question.id in question_ids]
    for question in missing:
        from .replay import replay_question
        state = replay_question(session, question.id, scheduler)
        question.state = QuestionState(**vars(state))
    session.flush()
    return len(missing)
