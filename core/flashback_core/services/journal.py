"""Diario del Worker por asignatura (D19).

Todo resultado trae `journal_entry`; el Core lo guarda, lo entrega en el
`input` de los trabajos siguientes y lo compacta (trabajo `journal_compact`)
cuando termina la actividad de la asignatura: al acabar su último trabajo
pendiente (subir un archivo, generar, verificar y corregir son una tanda).
Solo si el diario sin compactar supera JOURNAL_FORCE_TOKENS se compacta antes.
JOURNAL_MAX_TOKENS es el límite del diario ya compactado. El Worker nunca
escribe archivos: el Core proyecta `output/scratchpad/course.md`.
"""

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (Course, CourseJournal, CourseJournalEntry, Document, DocumentChunk, Job, Question,
                      utcnow)
from .paths import course_path
from .projection import _atomic_write

logger = logging.getLogger(__name__)
RECENT_ENTRIES = 40


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def pending_entries(session: Session, course_id: int) -> list[CourseJournalEntry]:
    return list(session.scalars(select(CourseJournalEntry).where(
        CourseJournalEntry.course_id == course_id, CourseJournalEntry.compacted_at.is_(None)
    ).order_by(CourseJournalEntry.id)))


def state_section(session: Session, course: Course) -> str:
    """Sección de estado generada por código (no por el modelo)."""
    docs = session.scalar(select(func.count(Document.id)).where(
        Document.course_id == course.id, Document.deleted_at.is_(None)))
    chunks = session.scalar(select(func.count(DocumentChunk.id)).join(Document).where(
        Document.course_id == course.id, Document.deleted_at.is_(None), DocumentChunk.retired_at.is_(None)))
    active = session.scalar(select(func.count(Question.id)).where(
        Question.course_id == course.id, Question.status == "active"))
    return (f"## Estado de la asignatura «{course.name}»\n"
            f"- Documentos vigentes: {docs}; fragmentos: {chunks}; preguntas activas: {active}.")


def journal_text(session: Session, course_id: int | None) -> str:
    """Texto que ve el Worker: estado + diario compactado + entradas recientes."""
    if course_id is None:
        return ""
    course = session.get(Course, course_id)
    if course is None:
        return ""
    journal = session.get(CourseJournal, course_id)
    parts = [state_section(session, course)]
    if journal and journal.content.strip():
        parts.append("## Diario\n" + journal.content.strip())
    entries = pending_entries(session, course_id)[-RECENT_ENTRIES:]
    if entries:
        parts.append("## Entradas recientes\n" + "\n".join(f"- {e.entry.strip()}" for e in entries))
    return "\n\n".join(parts)


def add_entry(session: Session, course_id: int | None, job_id: int, entry: str, settings: Settings) -> None:
    if course_id is None:
        return
    session.add(CourseJournalEntry(course_id=course_id, job_id=job_id, entry=entry.strip()))
    session.flush()
    maybe_enqueue_compaction(session, course_id, settings, finishing_job_id=job_id)


def maybe_enqueue_compaction(session: Session, course_id: int, settings: Settings,
                             finishing_job_id: int | None = None) -> Job | None:
    """Encola la compactación si la asignatura ya no tiene trabajo en curso.

    `finishing_job_id` es el trabajo cuyo resultado se está guardando: sigue en `claimed`, pero ya no cuenta como
    actividad. La compactación no encadena otra compactación (su propia entrada irá en la siguiente tanda).
    """
    finishing = session.get(Job, finishing_job_id) if finishing_job_id is not None else None
    if finishing is not None and finishing.type == "journal_compact":
        return None
    journal = session.get(CourseJournal, course_id)
    entries = pending_entries(session, course_id)
    if not entries:
        return None
    size = sum(estimate_tokens(e.entry) for e in entries)
    busy = session.scalar(select(Job.id).where(
        Job.course_id == course_id, Job.status.in_(["pending", "claimed"]), Job.type != "journal_compact",
        Job.id != (finishing_job_id or 0)).limit(1))
    if busy is not None and size <= settings.journal_force_tokens:
        return None
    existing = session.scalar(select(Job.id).where(
        Job.type == "journal_compact", Job.course_id == course_id,
        Job.status.in_(["pending", "claimed"])).limit(1))
    if existing is not None:
        return None
    job = Job(type="journal_compact", profile="build", course_id=course_id, priority=settings.priority_manual,
              payload={"journal": journal.content if journal else "",
                       "entries": [{"id": e.id, "entry": e.entry} for e in entries],
                       "max_tokens": settings.journal_max_tokens})
    session.add(job)
    session.flush()
    return job


def apply_compaction(session: Session, job: Job, output: dict) -> dict:
    content = output["journal"].strip()
    journal = session.get(CourseJournal, job.course_id)
    if journal is None:
        journal = CourseJournal(course_id=job.course_id)
        session.add(journal)
    journal.content, journal.tokens, journal.updated_at = content, estimate_tokens(content), utcnow()
    now = utcnow()
    ids = {e["id"] for e in job.payload.get("entries", [])}
    for entry in session.scalars(select(CourseJournalEntry).where(
            CourseJournalEntry.course_id == job.course_id, CourseJournalEntry.id.in_(ids))):
        entry.compacted_at = now
    return {"compacted": len(ids), "tokens": journal.tokens}


def project_journal(session: Session, course: Course, settings: Settings) -> None:
    """Proyección de solo lectura; un fallo de disco no invalida el diario en la base."""
    try:
        _atomic_write(course_path(settings, course.slug, "output/scratchpad/course.md"),
                      journal_text(session, course.id) + "\n")
    except OSError:
        logger.warning("no se pudo proyectar el diario de %s", course.slug, exc_info=True)
