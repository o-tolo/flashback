"""Deduplicación exacta y búsqueda de candidatos para el revisor."""

from dataclasses import dataclass
from datetime import datetime
import unicodedata

from sqlalchemy import select, text

from ..models import Question, utcnow


@dataclass
class DedupVerdict:
    action: str
    related_question_id: str | None = None
    similarity: float | None = None
    embedding: list[float] | None = None
    candidates: list | None = None


def exact_duplicate(session, statement, course_id, settings, candidate_id=None):
    key = unicodedata.normalize("NFKC", statement).lower().strip()
    for other in session.scalars(select(Question).where(Question.course_id == course_id,
            Question.status.in_(("active", "pending_verification")), Question.type == "mcq")):
        if other.id != candidate_id and unicodedata.normalize("NFKC", other.payload.get("statement", "")).lower().strip() == key:
            return other.id
    return None


def check_duplicate(session, text_to_check, course_id, settings, embedder, candidate_id=None):
    exact = exact_duplicate(session, text_to_check, course_id, settings, candidate_id)
    if exact:
        return DedupVerdict("drop", exact, 1.0)
    vectors = embedder.embed([text_to_check])
    return classify_embedding(session, vectors[0], course_id, settings, candidate_id) if vectors else DedupVerdict("accept")


def classify_embedding(session, embedding, course_id, settings, candidate_id=None):
    rows = session.execute(text(
        "SELECT v.question_id, vec_distance_cosine(v.embedding, :vec) AS distance "
        "FROM vec_questions v JOIN questions q ON q.id=v.question_id "
        "WHERE q.course_id=:course_id AND q.status='active' AND q.type='mcq' ORDER BY distance, q.id"),
        {"vec": str(embedding), "course_id": course_id}).fetchall()
    candidates = []
    for question_id, distance in rows:
        if question_id == candidate_id or 1.0 - distance < settings.dedup_judge_threshold:
            continue
        other = session.get(Question, question_id)
        candidates.append({"other_id": question_id, "other_statement": other.payload.get("statement", ""),
                           "other_answer": other.payload.get("answer", ""), "similarity": 1.0 - distance})
    first = candidates[0] if candidates else None
    return DedupVerdict("judge" if first else "accept", first["other_id"] if first else None,
                        first["similarity"] if first else None, embedding, candidates)


def insert_question_vector(session, question_id, embedding):
    session.execute(text("INSERT INTO vec_questions (question_id, embedding) VALUES (:qid, :vec)"),
                    {"qid": question_id, "vec": str(embedding)})


def insert_chunk_vector(session, chunk_id, embedding):
    session.execute(text("INSERT INTO vec_chunks (rowid, embedding) VALUES (:cid, :vec)"),
                    {"cid": chunk_id, "vec": str(embedding)})


def mark_embedded(obj, when: datetime | None = None):
    obj.embedded_at = when or utcnow()
