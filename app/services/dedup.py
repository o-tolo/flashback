"""Deduplicación por bandas de similitud coseno (decisión 12).

> drop  → descarte automático, registrado en judge_decisions
judge–drop → trabajo judge_dedup para arbitraje del LLM (auditable)
< judge → aceptación directa

Solo contra preguntas de la misma asignatura. Si el servicio de embeddings no
responde, la pregunta se acepta con `embedded_at` NULL (reintento perezoso).
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Question, utcnow
from .embeddings import EmbeddingClient

KNN_CANDIDATES = 20


@dataclass
class DedupVerdict:
    action: str  # "accept" | "judge" | "drop"
    related_question_id: str | None = None
    similarity: float | None = None
    embedding: list[float] | None = None


def check_duplicate(
    session: Session,
    text_to_check: str,
    course_id: int,
    settings: Settings,
    embedder: EmbeddingClient,
) -> DedupVerdict:
    vectors = embedder.embed([text_to_check])
    if vectors is None:
        return DedupVerdict(action="accept")  # diferido: embedded_at queda NULL
    embedding = vectors[0]

    rows = session.execute(
        text(
            "SELECT question_id, distance FROM vec_questions "
            "WHERE embedding MATCH :vec AND k = :k"
        ),
        {"vec": str(embedding), "k": KNN_CANDIDATES},
    ).fetchall()

    best: tuple[str, float] | None = None
    for question_id, distance in rows:
        other = session.get(Question, question_id)
        if other is None or other.course_id != course_id:
            continue
        similarity = 1.0 - distance
        if best is None or similarity > best[1]:
            best = (question_id, similarity)

    if best is None:
        return DedupVerdict(action="accept", embedding=embedding)
    related_id, sim = best
    if sim > settings.dedup_drop_threshold:
        return DedupVerdict("drop", related_id, sim, embedding)
    if sim >= settings.dedup_judge_threshold:
        return DedupVerdict("judge", related_id, sim, embedding)
    return DedupVerdict("accept", related_id, sim, embedding)


def insert_question_vector(session: Session, question_id: str, embedding: list[float]) -> None:
    session.execute(
        text("INSERT INTO vec_questions (question_id, embedding) VALUES (:qid, :vec)"),
        {"qid": question_id, "vec": str(embedding)},
    )


def insert_chunk_vector(session: Session, chunk_id: int, embedding: list[float]) -> None:
    session.execute(
        text("INSERT INTO vec_chunks (rowid, embedding) VALUES (:cid, :vec)"),
        {"cid": chunk_id, "vec": str(embedding)},
    )


def mark_embedded(obj, when: datetime | None = None) -> None:
    obj.embedded_at = when or utcnow()
