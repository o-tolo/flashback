## @file artifacts.py
# @brief Almacena Markdown y publica sus archivos tras el commit exterior.
# @details Conserva contenido y revisión en la base de datos; projection_dirty
# permite reintentar la publicación si falla el disco.
# @note El llamador confirma el almacenamiento; la reparación confirma sus propias
# sesiones. La base de datos y el disco no comparten una transacción atómica.
"""Artefactos Markdown persistentes, publicados solo tras el commit exterior."""

import logging

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import Settings
from ..models import Course, Document, GeneratedArtifact, Job
from .paths import course_path, validate_relative
from .projection import _atomic_write

## @brief Registra fallos de publicación y avisos de reparación por artefacto.
logger = logging.getLogger(__name__)
## @brief Identifica las intenciones de publicación en session.info.
# @details Asocia cada transacción con un mapa {artifact_id: Settings}; repetir
# un artefacto en la misma transacción sustituye su configuración.
# @note Las intenciones son temporales; projection_dirty queda persistido.
_PENDING = "artifact_projections"
## @brief Identifica en session.info si ya se instalaron los callbacks.
# @details El indicador permanece entre transacciones para evitar registros repetidos
# de after_commit y after_transaction_end.
_EVENTS = "artifact_projection_events"


## @brief Señala que el resultado Markdown entra en conflicto con la versión vigente.
# @details Distingue los conflictos de origen o destino de otros ValueError;
# process_result la convierte en ResultConflictError.
class ArtifactConflictError(ValueError):
    pass


## @brief Recupera las revisiones de los resúmenes de un curso, ordenadas por id.
# @details Selecciona kind="summary" para comparar altas, bajas y revisiones con
# el source_versions guardado al encolar un scratchpad.
# @param session Sesión SQLAlchemy cuya vista transaccional se consulta.
# @param course_id Identificador del curso cuyos resúmenes se enumeran.
# @return Lista de {"artifact_id": int, "revision": int}; vacía si no hay resúmenes.
# @exception SQLAlchemyError Se propaga si falla la consulta o su autoflush.
# @note Incluye los cambios visibles en la sesión; el llamador protege la comparación.
def source_versions(session, course_id):
    return [{"artifact_id": row.id, "revision": row.revision} for row in session.scalars(
        select(GeneratedArtifact).where(GeneratedArtifact.course_id == course_id,
                                       GeneratedArtifact.kind == "summary").order_by(GeneratedArtifact.id))]


## @brief Comprueba y extrae el Markdown de los alias del resultado.
# @details Exige texto con algún carácter distinto de espacios; si aparecen markdown
# y text, deben coincidir exactamente. Admite tamaños iguales al límite.
# @param result Diccionario del worker con markdown, text o ambos alias.
# @param settings Configuración de max_artifact_bytes, medido en bytes UTF-8.
# @return Cadena original de markdown o, si falta, text, sin recortar espacios.
# @exception ValueError Si result no es un diccionario, faltan alias, el texto es
# inválido, los alias difieren o se supera el límite. Encadena UnicodeError si falla
# la codificación UTF-8.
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


## @brief Guarda un artefacto con control de versiones y publicación diferida.
# @details Fija summary en output/summaries/<document_id>/summary.md o scratchpad
# en output/scratchpad/course.md según el tipo de trabajo.
# @param session Sesión del llamador; guarda las intenciones de publicación en info.
# @param job Trabajo summarize_document o update_scratchpad con id, curso y payload.
# @param result Diccionario con Markdown en markdown/text, validado por _markdown.
# @param settings Configuración del límite de bytes y de las rutas de publicación.
# @return Diccionario {"artifact_id": int, "relative_path": str} del artefacto preparado.
# @exception ArtifactConflictError Si cambia content_hash, job.id es menor que
# last_job_id, falta base_revision en un destino sin last_job_id o difieren
# base_revision o source_versions cuando se proporcionan.
# @exception ValueError Por Markdown inválido, curso inexistente, tipo no admitido,
# document_id que no sea entero positivo (bool excluido), documento ausente, ajeno
# o borrado, o content_hash no textual.
# @exception SQLAlchemyError Si fallan consultas, autoflush o flush.
# @note El llamador protege las comparaciones y confirma junto con el estado del job,
# o revierte si falla. También comprueba invalidated_at y las entregas repetidas.
def store_artifact(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    """Valida y guarda el resultado sin commit ni escrituras al filesystem."""
    content = _markdown(result, settings)
    course = session.get(Course, job.course_id) if job.course_id is not None else None
    if course is None:
        raise ValueError("curso del trabajo inexistente")

    document_id = None
    if job.type == "summarize_document":
        # Comprobamos que el documento siga disponible en el curso y conserve el hash recibido.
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

    # Recuperamos el destino para comprobar el orden de los trabajos y su revisión.
    artifact = session.scalar(select(GeneratedArtifact).where(
        GeneratedArtifact.course_id == course.id,
        GeneratedArtifact.relative_path == relative_path,
    ))
    if artifact is not None and artifact.last_job_id is not None and job.id < artifact.last_job_id:
        raise ArtifactConflictError("un resultado posterior ya sustituyó este artefacto")
    if artifact is not None and artifact.last_job_id is None and "base_revision" not in (job.payload or {}):
        raise ArtifactConflictError("artefacto heredado sin snapshot; vuelve a encolar manualmente")
    # Comparamos base_revision con cero si todavía no existe el artefacto.
    if "base_revision" in (job.payload or {}) and job.payload["base_revision"] != (artifact.revision if artifact else 0):
        raise ArtifactConflictError("artefacto modificado desde el encolado")
    if job.type == "update_scratchpad":
        # Comparamos source_versions solo si el trabajo incluye ese snapshot.
        payload = job.payload or {}
        if "source_versions" in payload and payload["source_versions"] != source_versions(session, course.id):
            raise ArtifactConflictError("los resúmenes cambiaron desde el encolado")
    # Iniciamos revision en 1 al insertar o incrementamos la revisión existente.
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
    # Forzamos estas actualizaciones aunque otra sesión haya reparado la proyección.
    for name in ("content", "projection_dirty", "projection_error"):
        flag_modified(artifact, name)
    session.flush()

    # Instalamos los callbacks una sola vez por sesión.
    if not session.info.get(_EVENTS):
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_transaction_end", _after_transaction_end)
        session.info[_EVENTS] = True
    # Asociamos la publicación al savepoint actual o a la transacción exterior.
    transaction = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_PENDING, {}).setdefault(transaction, {})[artifact.id] = settings
    return {"artifact_id": artifact.id, "relative_path": relative_path}


## @brief Promueve intenciones de savepoint o publica tras el commit exterior.
# @details Atiende after_commit; captura y registra los fallos de publicación
# de cada artefacto para continuar con los siguientes.
# @param session Sesión que acaba de confirmar una transacción o liberar un savepoint.
# @note El commit ya ocurrió; projection_dirty permite reintentar. Si falla guardar
# el diagnóstico en la base de datos, el detalle queda solo en el log.
def _after_commit(session: Session) -> None:
    pending = session.info.get(_PENDING, {})
    nested = session.get_nested_transaction()
    if nested is not None:
        # Fusionamos las intenciones con las del padre; las del savepoint prevalecen.
        staged = pending.pop(nested, {})
        if staged:
            pending.setdefault(nested.parent, {}).update(staged)
        return
    # Consumimos las intenciones y publicamos cada artefacto con una sesión nueva.
    session.info.pop(_PENDING, None)
    for staged in pending.values():
        for artifact_id, settings in staged.items():
            try:
                _repair_artifacts(session.get_bind(), settings, [artifact_id])
            except Exception:
                logger.exception("No se pudo publicar el artefacto %s", artifact_id)


## @brief Elimina las intenciones de una transacción terminada sin publicarlas.
# @details Atiende after_transaction_end. _after_commit ya promovió las intenciones
# de los savepoints confirmados; aquí descartamos las de los revertidos.
# @param session Sesión propietaria del mapa de intenciones.
# @param transaction Transacción terminada; parent distingue la raíz de las anidadas.
# @note Limpia las intenciones en memoria y conserva el indicador _EVENTS.
def _after_transaction_end(session: Session, transaction) -> None:
    pending = session.info.get(_PENDING, {})
    pending.pop(transaction, None)
    if transaction.parent is None or not pending:
        session.info.pop(_PENDING, None)


## @brief Reintenta la publicación de todos los artefactos con projection_dirty.
# @param bind Engine o conexión SQLAlchemy para las sesiones de reparación.
# @param settings Configuración de las rutas de publicación.
# @return Diccionario {"projected": int, "failed": int} de escrituras y fallos
# capturados; excluye filas desaparecidas o ya limpias.
# @exception SQLAlchemyError Si fallan consultas, BEGIN IMMEDIATE o commits.
# @note Delega en _repair_artifacts, que confirma cada artefacto por separado.
def repair_artifacts(bind, settings: Settings) -> dict:
    """Reintenta las proyecciones dirty usando únicamente contenido confirmado."""
    return _repair_artifacts(bind, settings)


## @brief Publica el contenido persistido y guarda los fallos de cada artefacto.
# @details Captura OSError, ValueError y RuntimeError al resolver el curso, validar
# la ruta o escribir: guarda projection_error, conserva projection_dirty y avisa
# en el log. Cada fila procesada se confirma antes de continuar.
# @param bind Engine o conexión SQLAlchemy compatible con BEGIN IMMEDIATE de SQLite.
# @param settings Configuración de la raíz de datos y las rutas del curso.
# @param artifact_ids Identificadores en el orden recibido, sin deduplicar; None
# selecciona los pendientes por id y una lista vacía no procesa nada.
# @return Diccionario {"projected": int, "failed": int}; excluye filas ausentes o limpias.
# @exception SQLAlchemyError Si fallan consultas, BEGIN IMMEDIATE o commits;
# estos errores se propagan y no incrementan failed.
# @note Si se reemplaza el archivo y falla el commit, projection_dirty permite
# reintentar. Los artefactos ya confirmados del lote conservan sus cambios.
def _repair_artifacts(bind, settings: Settings, artifact_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    if artifact_ids is None:
        with Session(bind=bind) as session:
            artifact_ids = list(session.scalars(select(GeneratedArtifact.id).where(
                GeneratedArtifact.projection_dirty.is_(True),
            ).order_by(GeneratedArtifact.id)))
    for artifact_id in artifact_ids:
        with Session(bind=bind) as session:
            # Bloqueamos escritores desde la lectura hasta la publicación y el commit.
            session.execute(text("BEGIN IMMEDIATE"))
            artifact = session.get(GeneratedArtifact, artifact_id)
            if artifact is None or not artifact.projection_dirty:
                continue
            try:
                course = session.get(Course, artifact.course_id)
                if course is None:
                    raise ValueError("curso del artefacto inexistente")
                # Resolvemos el destino dentro del curso antes del reemplazo atómico en UTF-8.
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
