"""Reintento diferido sin inferencia local ni procesos en segundo plano."""

from sqlalchemy import select, text

from ..models import Job, Question, utcnow
from .dedup import classify_embedding, insert_question_vector
from .judges import record_judge_decision
from .mcq import is_valid_mcq
from .projection import project_document_questions
from .questions import question_document


def retry_questions(session, settings, embedder, limit=100):
    stats = {"embedded": 0, "suspended": 0, "judged": 0, "pending": 0}
    pending = []
    for question in session.scalars(select(Question).where(Question.status == "active",
        Question.type == "mcq", Question.embedded_at.is_(None)).order_by(Question.created_at, Question.id).limit(limit)):
        if not is_valid_mcq(question.payload, settings):
            continue
        existing = session.execute(text("SELECT rowid FROM vec_questions WHERE question_id=:id LIMIT 1"), {"id": question.id}).first()
        if existing:
            question.embedded_at = utcnow()
        else:
            pending.append(question)
    if pending:
        vectors = embedder.embed([q.payload["statement"] for q in pending])
        if vectors is None:
            stats["pending"] = len(pending)
            return stats
        for question, vector in zip(pending, vectors):
            verdict = classify_embedding(session, vector, question.course_id, settings, candidate_id=question.id)
            if verdict.action == "drop":
                record_judge_decision(session, question, kind="dedup", related_question_id=verdict.related_question_id,
                                      verdict="dropped", reasoning="Deduplicación diferida tras recuperar embeddings")
                document = question_document(session, question)
                if document is not None:
                    project_document_questions(session, document, settings)
                stats["suspended"] += 1
            else:
                insert_question_vector(session, question.id, vector)
                question.embedded_at = utcnow()
                stats["embedded"] += 1
                if verdict.action == "judge":
                    related = session.get(Question, verdict.related_question_id)
                    session.add(Job(type="judge_dedup", course_id=question.course_id, chunk_id=question.chunk_id,
                        priority=settings.priority_judge, payload={"question_id": question.id,
                        "related_question_id": related.id, "statement": question.payload["statement"],
                        "related_statement": related.payload["statement"], "similarity": verdict.similarity}))
                    stats["judged"] += 1
            session.flush()
    return stats
