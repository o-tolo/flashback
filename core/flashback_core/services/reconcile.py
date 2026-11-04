"""Reconciliación de fragmentos al re-ingerir un Apunte editado (D10, chunker punto 7).

Un fragmento cuyo texto cambia no se muestra nunca como «obsoleto»: si hay un
fragmento nuevo con la misma ruta de encabezados y solapamiento de texto
≥ CHUNK_REMAP_OVERLAP (difflib, sin embeddings), el antiguo pasa a `superseded`
y sus preguntas se verifican contra el texto nuevo (se re-enlazan si el revisor
las aprueba, se retiran si no). Sin sustituto, el fragmento queda `missing` y
sus preguntas se suspenden de forma reversible.
"""

from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import DocumentChunk, Question, utcnow
from .verification import enqueue_verification


def overlap(old: str, new: str) -> float:
    return SequenceMatcher(None, old, new, autojunk=False).ratio()


def reconcile_chunks(session: Session, old_missing: list[DocumentChunk], new_chunks: list[DocumentChunk],
                     settings: Settings, retire, remove_vector, invalidate_jobs) -> dict:
    """Empareja cada fragmento desaparecido con su mejor sustituto. Devuelve contadores."""
    stats = {"superseded": 0, "missing": 0, "reverify_jobs": 0}
    taken: set[int] = set()
    for old in old_missing:
        if old.retired_at is not None:
            continue
        best, best_score = None, 0.0
        for candidate in new_chunks:
            if candidate.id in taken or candidate.heading_path != old.heading_path:
                continue
            score = overlap(old.content, candidate.content)
            if score > best_score:
                best, best_score = candidate, score
        if best is None or best_score < settings.chunk_remap_overlap:
            retire(session, old)
            stats["missing"] += 1
            continue
        taken.add(best.id)
        old.ordinal, old.retired_at = -old.id, utcnow()
        old.status, old.superseded_by = "superseded", best.id
        remove_vector(session, old)
        invalidate_jobs(session, old)
        questions = list(session.scalars(select(Question).where(
            Question.chunk_id == old.id, Question.status.in_(["active", "pending_verification"]))))
        for question in questions:
            question.status, question.source_suspended = "suspended", True
        stats["superseded"] += 1
        if questions:
            parent = type("Origin", (), {"id": None, "course_id": old.document.course_id})()
            enqueue_verification(session, parent, best, questions, [], 0, settings, reverify=True)
            stats["reverify_jobs"] += 1
    return stats
