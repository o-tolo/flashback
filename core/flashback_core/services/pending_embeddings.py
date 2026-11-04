## @file pending_embeddings.py
# @brief Recuperación por lotes de vectorización pendiente con la misma política de deduplicación.

"""Reintento diferido sin inferencia local ni procesos en segundo plano."""

from sqlalchemy import select, text

from ..models import Question, utcnow
from .dedup import insert_question_vector
from .mcq import is_valid_mcq


def retry_questions(session, settings, embedder, limit=100):
    # Reunimos en pending las MCQ activas que todavía necesitan vector.
    stats = {"embedded": 0, "suspended": 0, "judged": 0, "pending": 0}
    pending = []
    for question in session.scalars(select(Question).where(Question.status == "active",
        Question.type == "mcq", Question.embedded_at.is_(None)).order_by(Question.created_at, Question.id).limit(limit)):
        if not is_valid_mcq(question.payload, settings):
            continue
        existing = session.execute(text("SELECT rowid FROM vec_questions WHERE question_id=:id LIMIT 1"), {"id": question.id}).first()
        if existing:
            # Si el vector ya existe, reparamos únicamente embedded_at.
            question.embedded_at = utcnow()
        else:
            pending.append(question)
    if pending:
        # Solicitamos los vectores en un lote y comparamos cada pregunta con los ya insertados.
        vectors = embedder.embed([q.payload["statement"] for q in pending])
        if vectors is None:
            stats["pending"] = len(pending)
            return stats
        for question, vector in zip(pending, vectors):
            insert_question_vector(session, question.id, vector)
            question.embedded_at = utcnow()
            stats["embedded"] += 1
            session.flush()
    return stats
