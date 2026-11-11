"""Mejora de explicaciones: un trabajo `improve_explanation` por pregunta."""

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import DocumentChunk, Job, Question

# Estados en los que una pregunta sigue viva y merece una explicación mejor.
IMPROVABLE = ("active", "pending_verification")


def improvement_payload(session: Session, question: Question) -> dict:
    """Pregunta completa, explicación actual y el fragmento del que salió (si todavía existe)."""
    chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
    live = chunk is not None and chunk.retired_at is None
    return {"question_id": question.id, "statement": question.payload.get("statement", ""),
            "answer": question.payload.get("answer", ""), "distractors": list(question.payload.get("distractors", [])),
            "explanation": question.payload.get("explanation", ""),
            "heading_path": chunk.heading_path if live else "", "content": chunk.content if live else "",
            "language": chunk.document.language if live and chunk.document is not None else "es"}


def _already_queued(session: Session, question_id: str) -> bool:
    return session.execute(text(
        "SELECT 1 FROM jobs WHERE type='improve_explanation' AND status IN ('pending','claimed') "
        "AND json_extract(payload,'$.question_id')=:q LIMIT 1"), {"q": question_id}).first() is not None


## @brief Encola la mejora de la explicación de una pregunta.
# @param priority Prioridad del trabajo: manual (10) para una petición del usuario, masiva (0) para un lote.
# @return El trabajo creado, o None si la pregunta ya tiene uno pendiente o en curso.
def enqueue_explanation_improvement(session: Session, question: Question, settings: Settings, priority: int) -> Job | None:
    if _already_queued(session, question.id):
        return None
    job = Job(type="improve_explanation", profile="generate", course_id=question.course_id, chunk_id=question.chunk_id,
              payload=improvement_payload(session, question), priority=priority)
    session.add(job)
    session.flush()
    return job


## @brief Encola un trabajo por cada pregunta viva (activa o pendiente de verificar), de una asignatura o de todas.
# @return Ids de los trabajos creados, con prioridad masiva para no adelantar peticiones manuales.
def enqueue_course_improvements(session: Session, settings: Settings, course_id: int | None = None) -> list[int]:
    query = select(Question).where(Question.status.in_(IMPROVABLE), Question.type == "mcq").order_by(Question.created_at, Question.id)
    if course_id is not None:
        query = query.where(Question.course_id == course_id)
    created = []
    for question in session.scalars(query):
        job = enqueue_explanation_improvement(session, question, settings, settings.priority_bulk)
        if job is not None:
            created.append(job.id)
    return created
