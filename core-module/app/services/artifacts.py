"""Artefactos Markdown persistentes, publicados solo tras el commit exterior."""

import logging

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import Settings
from ..models import Course, Document, GeneratedArtifact, Job
from .paths import course_path, validate_relative
from .projection import _atomic_write

logger = logging.getLogger(__name__)
_PENDING = "artifact_projections"
_EVENTS = "artifact_projection_events"


class ArtifactConflictError(ValueError):
    pass


def source_versions(session, course_id):
    return [{"artifact_id": row.id, "revision": row.revision} for row in session.scalars(
        select(GeneratedArtifact).where(GeneratedArtifact.course_id == course_id,
                                       GeneratedArtifact.kind == "summary").order_by(GeneratedArtifact.id))]


def _markdown(result: dict, settings: Settings) -> str:
    if not isinstance(result, dict):
        raise ValueError("result debe ser un objeto con markdown o text")
    values = [result[key] for key in ("markdown", "text") if key in result]
    if not values or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("markdown/text debe ser texto no vacío")
    if len(values) == 2 and values[0] != values[1]:
        raise ValueError("markdown y text son contradictorios")
    try:
        size = len(values[0].encode("utf-8"))
    except UnicodeError as exc:
        raise ValueError("markdown/text debe ser UTF-8 válido") from exc
    if size > settings.max_artifact_bytes:
        raise ValueError("artefacto supera max_artifact_bytes")
    return values[0]


def store_artifact(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    """Valida y guarda el resultado sin commit ni escrituras al filesystem."""
    content = _markdown(result, settings)
    course = session.get(Course, job.course_id) if job.course_id is not None else None
    if course is None:
        raise ValueError("curso del trabajo inexistente")

    document_id = None
    if job.type == "summarize_document":
        payload = job.payload
        document_id = payload.get("document_id") if isinstance(payload, dict) else None
        if type(document_id) is not int or document_id <= 0:
            raise ValueError("payload.document_id debe ser un entero positivo")
        document = session.get(Document, document_id)
        if (document is None or document.course_id != course.id
                or document.deleted_at is not None):
            raise ValueError("documento origen inexistente o ajeno al curso")
        if "content_hash" in payload and not isinstance(payload["content_hash"], str):
            raise ValueError("content_hash debe ser texto")
        if "content_hash" in payload and payload["content_hash"] != document.content_hash:
            raise ArtifactConflictError("versión del documento origen ya no es vigente")
        kind = "summary"
        relative_path = f"output/summaries/{document.id}/summary.md"
    elif job.type == "update_scratchpad":
        kind = "scratchpad"
        relative_path = "output/scratchpad/course.md"
    else:
        raise ValueError("tipo de trabajo sin artefacto Markdown")

    artifact = session.scalar(select(GeneratedArtifact).where(
        GeneratedArtifact.course_id == course.id,
        GeneratedArtifact.relative_path == relative_path,
    ))
    if artifact is not None and artifact.last_job_id is not None and job.id < artifact.last_job_id:
        raise ArtifactConflictError("un resultado posterior ya sustituyó este artefacto")
    if artifact is not None and artifact.last_job_id is None and "base_revision" not in (job.payload or {}):
        raise ArtifactConflictError("artefacto heredado sin snapshot; vuelve a encolar manualmente")
    if "base_revision" in (job.payload or {}) and job.payload["base_revision"] != (artifact.revision if artifact else 0):
        raise ArtifactConflictError("artefacto modificado desde el encolado")
    if job.type == "update_scratchpad":
        payload = job.payload or {}
        if "source_versions" in payload and payload["source_versions"] != source_versions(session, course.id):
            raise ArtifactConflictError("los resúmenes cambiaron desde el encolado")
    if artifact is None:
        artifact = GeneratedArtifact(course_id=course.id, relative_path=relative_path)
        session.add(artifact)
    else:
        artifact.revision += 1
    artifact.last_job_id = job.id
    artifact.document_id = document_id
    artifact.kind = kind
    artifact.content = content
    artifact.projection_dirty = True
    artifact.projection_error = None
    # La publicación usa otra sesión: esta instancia puede conservar valores antiguos.
    for name in ("content", "projection_dirty", "projection_error"):
        flag_modified(artifact, name)
    session.flush()

    if not session.info.get(_EVENTS):
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_transaction_end", _after_transaction_end)
        session.info[_EVENTS] = True
    transaction = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_PENDING, {}).setdefault(transaction, {})[artifact.id] = settings
    return {"artifact_id": artifact.id, "relative_path": relative_path}


def _after_commit(session: Session) -> None:
    pending = session.info.get(_PENDING, {})
    nested = session.get_nested_transaction()
    if nested is not None:
        # RELEASE SAVEPOINT conserva la intención, pero todavía no publica.
        staged = pending.pop(nested, {})
        if staged:
            pending.setdefault(nested.parent, {}).update(staged)
        return
    session.info.pop(_PENDING, None)
    for staged in pending.values():
        for artifact_id, settings in staged.items():
            try:
                _repair_artifacts(session.get_bind(), settings, [artifact_id])
            except Exception:
                # El commit ya ocurrió; dirty permite reparar sin repetir el job.
                logger.exception("No se pudo publicar el artefacto %s", artifact_id)


def _after_transaction_end(session: Session, transaction) -> None:
    # También descarta intenciones al cerrar la sesión sin confirmar.
    pending = session.info.get(_PENDING, {})
    pending.pop(transaction, None)
    if transaction.parent is None or not pending:
        session.info.pop(_PENDING, None)


def repair_artifacts(bind, settings: Settings) -> dict:
    """Reintenta las proyecciones dirty usando únicamente contenido confirmado."""
    return _repair_artifacts(bind, settings)


def _repair_artifacts(bind, settings: Settings, artifact_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    if artifact_ids is None:
        with Session(bind=bind) as session:
            artifact_ids = list(session.scalars(select(GeneratedArtifact.id).where(
                GeneratedArtifact.projection_dirty.is_(True),
            ).order_by(GeneratedArtifact.id)))
    for artifact_id in artifact_ids:
        with Session(bind=bind) as session:
            # Serializa snapshot, rename y limpieza de dirty frente a otros escritores.
            session.execute(text("BEGIN IMMEDIATE"))
            artifact = session.get(GeneratedArtifact, artifact_id)
            if artifact is None or not artifact.projection_dirty:
                continue
            try:
                course = session.get(Course, artifact.course_id)
                if course is None:
                    raise ValueError("curso del artefacto inexistente")
                path = course_path(settings, course.slug, validate_relative(artifact.relative_path))
                _atomic_write(path, artifact.content)
            except (OSError, ValueError, RuntimeError) as exc:
                artifact.projection_error = str(exc)
                stats["failed"] += 1
                logger.warning("Proyección pendiente para artefacto %s: %s", artifact_id, exc)
            else:
                artifact.projection_dirty = False
                artifact.projection_error = None
                stats["projected"] += 1
            session.commit()
    return stats
