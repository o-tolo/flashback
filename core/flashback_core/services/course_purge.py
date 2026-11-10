"""Eliminación completa de una asignatura: documentos, preguntas, historial, trabajos y archivos.

A diferencia de `operations.delete_course` (solo asignaturas vacías), esto borra también el historial de la
asignatura. Antes de borrar se toma una copia de la base; la carpeta de la asignatura se archiva en
`archive/courses/` (no se destruye) junto con los repasos retirados del diario.
"""

import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Course, Document, Job, Question, ReviewLog
from .backup import backup_db, dump_questions, remove_reviews
from .paths import course_path, data_path

logger = logging.getLogger(__name__)


## @brief Elimina la asignatura `slug` con todo lo que depende de ella.
# @details Toma antes una copia de la base. Las filas dependientes caen por ON DELETE CASCADE y los triggers de
# réplica generan las bajas que el móvil necesita para olvidar el curso y sus preguntas. Las verificaciones y las
# ejecuciones de generación no tienen clave foránea hacia la asignatura y se borran aparte.
# @param session Sesión del catálogo; se confirma la transacción.
# @param settings Configuración con DATA_DIR.
# @param slug Identificador de la asignatura.
# @return Resumen con documentos, preguntas, repasos y trabajos eliminados y la ruta de archivo relativa a DATA_DIR.
# @exception HTTPException 404 si la asignatura no existe.
def purge_course(session: Session, settings: Settings, slug: str) -> dict:
    session.rollback()
    if session.scalar(select(Course.id).where(Course.slug == slug)) is None:
        raise HTTPException(404, "asignatura no encontrada")
    if backup_db(settings) is None:
        raise HTTPException(500, "no se pudo copiar la base de datos antes de eliminar; no se ha borrado nada")
    session.execute(text("BEGIN IMMEDIATE"))
    course_id = session.scalar(select(Course.id).where(Course.slug == slug))
    if course_id is None:
        session.rollback()
        raise HTTPException(404, "asignatura no encontrada")
    question_ids = set(session.scalars(select(Question.id).where(Question.course_id == course_id)))
    summary = {
        "deleted": slug,
        "documents": session.scalar(select(func.count()).select_from(Document).where(Document.course_id == course_id)),
        "questions": len(question_ids),
        "reviews": session.scalar(select(func.count()).select_from(ReviewLog).join(
            Question, Question.id == ReviewLog.question_id).where(Question.course_id == course_id)),
        "jobs": session.scalar(select(func.count()).select_from(Job).where(Job.course_id == course_id)),
    }
    params = {"c": course_id}
    session.execute(text(
        "DELETE FROM verifications WHERE (target_kind='question' AND target_id IN "
        "(SELECT id FROM questions WHERE course_id=:c)) OR document_id IN (SELECT id FROM documents WHERE course_id=:c)"), params)
    session.execute(text("DELETE FROM generation_runs WHERE job_id IN (SELECT id FROM jobs WHERE course_id=:c)"), params)
    session.execute(text("DELETE FROM courses WHERE id=:c"), params)
    session.commit()
    session.expire_all()
    # Fuera de la transacción: la base ya está confirmada y estos pasos se pueden repetir a mano si fallan.
    root = course_path(settings, slug)
    archived = data_path(settings, "archive", "courses", f"{slug}-{uuid4()}")
    try:
        archived.mkdir(parents=True, exist_ok=True)
        if root.exists():
            target = archived / "files"
            root.rename(target)
            for child in list(target.iterdir()):
                child.rename(archived / child.name)
            target.rmdir()
        removed = remove_reviews(settings, question_ids)
        if removed:
            (archived / "reviews-removed.jsonl").write_text("".join(line + "\n" for line in removed), encoding="utf-8")
    except OSError:
        logger.exception("La asignatura %s se eliminó de la base, pero no se pudo archivar todo su contenido", slug)
    dump_questions(settings, force=True)
    summary["archived"] = str(archived.relative_to(settings.data_dir.resolve())) if archived.exists() else None
    return summary
