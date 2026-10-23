## @file integrity.py
# @brief API administrativa de diagnóstico y reparación manual de estados y proyecciones.

"""Diagnóstico y reparaciones manuales, restringidos al administrador."""

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..models import Document, ReviewLog, GeneratedArtifact
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.projection import repair_projections
from ..services.questions import questions_missing_state, repair_question_states

## @brief Router bajo /admin/integrity accesible solo a admin; agrupa diagnóstico y reparaciones explícitas.
router = APIRouter(prefix="/admin/integrity", tags=["integrity"],
                   dependencies=[Depends(require_role("admin"))])


## @brief Lista preguntas que necesitan estado de memoria y todavía no lo tienen.
# @details Incluye activas o preguntas con historial y expone has_history para distinguir reparaciones desde
# logs de un estado inicial nuevo; no modifica material al diagnosticar.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto con missing_count y questions[{id,status,has_history}].
@router.get("/question-states")
def question_states(session: Session = Depends(get_session)):
    """Preguntas activas o con historial que carecen de estado de repaso."""
    missing = questions_missing_state(session)
    return {"missing_count": len(missing), "questions": [
        {"id": q.id, "status": q.status, "has_history": session.scalar(
            select(ReviewLog.id).where(ReviewLog.question_id == q.id).limit(1)) is not None}
        for q in missing
    ]}


## @brief Crea los estados ausentes de forma serializada y conservadora.
# @details BEGIN IMMEDIATE protege diagnóstico y reparación; el replay recupera memoria histórica sin
# sobrescribir estados existentes. Confirma y vuelve a calcular el número de ausentes.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return Objeto repaired y missing_count después de confirmar.
# @exception ReplayVersionError si falta un evaluador histórico compatible.
@router.post("/question-states/repair")
def repair_states(session: Session = Depends(get_session), scheduler: Scheduler = Depends(get_scheduler)):
    """Crea solo estados ausentes; reconstruye el progreso desde los logs ordenados."""
    session.execute(text("BEGIN IMMEDIATE"))
    repaired = repair_question_states(session, scheduler)
    session.commit()
    return {"repaired": repaired, "missing_count": len(questions_missing_state(session))}


## @brief Informa de proyecciones de preguntas que no reflejan el contenido confirmado.
# @details Consulta Document.projection_dirty y devuelve el diagnóstico persistido de disco sin escanear
# fuentes ni solicitar generación.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto pending_count y documents[{id,relative_path,error}].
@router.get("/projections")
def projections(session: Session = Depends(get_session)):
    # dirty identifica archivos que no reflejan SQLite; projection_error conserva la causa para diagnóstico manual.
    pending = session.scalars(select(Document).where(Document.projection_dirty.is_(True))).all()
    return {"pending_count": len(pending), "documents": [
        {"id": doc.id, "relative_path": doc.relative_path, "error": doc.projection_error}
        for doc in pending
    ]}


## @brief Reintenta publicar los archivos de preguntas que siguen pendientes.
# @details Recupera bind y cierra la sesión de la petición antes de abrir sesiones independientes de
# reparación. Solo utiliza contenido ya confirmado en SQLite.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Contadores projected y failed de la reparación.
# @note No repite trabajos del worker ni importa cambios manuales de Markdown.
@router.post("/projections/repair")
def repair_files(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    """Reintenta únicamente proyecciones confirmadas que siguen pendientes."""
    bind = session.get_bind()
    # La reparación abre sus propias sesiones sobre bind; cerrar esta libera cualquier snapshot de lectura anterior.
    session.close()
    return repair_projections(bind, settings)


## @brief Diagnostica resúmenes y scratchpads pendientes de publicación.
# @details Lee generated_artifacts dirty con su tipo, ruta relativa y último error; el contenido confirmado
# permanece disponible aunque el filesystem falle.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto pending_count y artifacts[{id,kind,relative_path,error}].
@router.get("/artifacts")
def artifacts(session: Session = Depends(get_session)):
    # El diagnóstico de resúmenes/scratchpad usa el contenido confirmado de la BD, sin volver a ejecutar inferencia.
    rows = session.scalars(select(GeneratedArtifact).where(GeneratedArtifact.projection_dirty.is_(True))).all()
    return {"pending_count": len(rows), "artifacts": [{"id": a.id, "kind": a.kind,
            "relative_path": a.relative_path, "error": a.projection_error} for a in rows]}


## @brief Reintenta proyecciones pendientes de artefactos confirmados.
# @details Cierra la sesión de lectura y delega cada publicación a su sesión de reparación con bloqueo de
# escritura. Mantiene versión del contenido y diagnóstico ante nuevos fallos.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Contadores projected y failed por publicación intentada.
@router.post("/artifacts/repair")
def repair_generated(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    # Reintentar la publicación de artefactos no duplica jobs ni modifica la revisión del contenido ya aceptado.
    from ..services.artifacts import repair_artifacts
    bind = session.get_bind()
    session.close()
    return repair_artifacts(bind, settings)
