"""Contexto compatible del worker: FOCUS actual, BACKGROUND y AVOID."""

from sqlalchemy import select, text

from ..models import Job, Question
from .mcq import is_valid_mcq
from .projection import document_questions
from .stats import coverage


def generation_payload(session, document, chunk, settings):
    current = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (c.ordinal, c.id))
    position = next(i for i, c in enumerate(current) if c.id == chunk.id)
    avoid = []
    questions = document_questions(session, document)
    for question in reversed(questions):
        if question.status == "active" and is_valid_mcq(question.payload, settings):
            avoid.append(question.payload["statement"])
            if len(avoid) >= settings.generation_avoid_recent:
                break
    if settings.generation_avoid_recent == 0:
        avoid = []
    vector = session.execute(text("SELECT embedding FROM vec_chunks WHERE rowid=:id"), {"id": chunk.id}).scalar()
    if vector is not None and settings.generation_avoid_similar:
        ids = session.execute(text("""SELECT q.id FROM questions q JOIN vec_questions v ON v.question_id=q.id
            WHERE q.course_id=:course AND q.status='active'
            ORDER BY vec_distance_cosine(v.embedding,:vec),q.id LIMIT :limit"""),
            {"course": document.course_id, "vec": vector, "limit": settings.generation_avoid_similar}).scalars()
        for question_id in ids:
            question = session.get(Question, question_id)
            if is_valid_mcq(question.payload, settings):
                avoid.append(question.payload["statement"])
    size = settings.generation_background_chars
    return {"heading_path": chunk.heading_path, "content": chunk.content, "language": document.language,
            "background_before": current[position - 1].content[-size:] if position and size else "",
            "background_after": current[position + 1].content[:size] if position + 1 < len(current) and size else "",
            "avoid": list(dict.fromkeys(avoid))}


def generate_more(session, document, settings, n):
    metrics = {c["id"]: c["active_questions"] for c in coverage(session, document.course_id, settings)["chunks"]}
    chunks = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (metrics.get(c.id, 0), c.ordinal, c.id))
    jobs = []
    for chunk in chunks:
        if len(jobs) >= n:
            break
        pending = session.scalar(select(Job.id).where(Job.type == "generate_chunk", Job.chunk_id == chunk.id,
                                  Job.invalidated_at.is_(None), Job.status.in_(["pending", "claimed"])).limit(1))
        if pending is not None:
            continue
        job = Job(type="generate_chunk", course_id=document.course_id, chunk_id=chunk.id,
                  payload=generation_payload(session, document, chunk, settings), priority=settings.priority_manual)
        session.add(job)
        session.flush()
        jobs.append(job.id)
    return jobs
