## @file integrity.py
# @brief API administrativa de diagnóstico y reparación manual de estados y proyecciones.

"""Diagnóstico y reparaciones manuales, restringidos al administrador."""

from fastapi import APIRouter, Depends
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..models import Document, ReviewLog
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.projection import repair_projections
from ..services.questions import questions_missing_state, repair_question_states

## @brief Router bajo /admin/integrity accesible solo a admin; agrupa diagnóstico y reparaciones explícitas.
router = APIRouter(prefix="/admin/integrity", tags=["integrity"],
                   dependencies=[Depends(require_role("admin"))])


## @brief Lista preguntas que necesitan estado de memoria y todavía no lo tienen.
# @details Consulta las preguntas sin estado y añade has_history para distinguir las que tienen reseñas
# guardadas.
# @param session Sesión para consultar preguntas sin estado y sus logs.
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
# @details Reserva la escritura, reconstruye los estados ausentes y confirma los cambios antes de contar los
# que faltan.
# @param session Sesión que reserva y confirma la reparación de estados.
# @param scheduler Planificador FSRS que calcula las transiciones de memoria.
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
# @details Consulta projection_dirty y projection_error en Document para localizar archivos pendientes.
# @param session Sesión para consultar documentos con projection_dirty.
# @return Objeto pending_count y documents[{id,relative_path,error}].
@router.get("/projections")
def projections(session: Session = Depends(get_session)):
    pending = session.scalars(select(Document).where(Document.projection_dirty.is_(True))).all()
    return {"pending_count": len(pending), "documents": [
        {"id": doc.id, "relative_path": doc.relative_path, "error": doc.projection_error}
        for doc in pending
    ]}


## @brief Reintenta publicar los archivos de preguntas que siguen pendientes.
# @details Cierra la sesión de lectura y publica desde sesiones nuevas el contenido ya confirmado en SQLite.
# @param session Sesión de lectura que se cierra antes de publicar los archivos.
# @param settings DATA_DIR donde se publican los archivos de preguntas.
# @return Contadores projected y failed de la reparación.
# @note No repite trabajos del worker ni importa cambios manuales de Markdown.
@router.post("/projections/repair")
def repair_files(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    """Reintenta únicamente proyecciones confirmadas que siguen pendientes."""
    bind = session.get_bind()
    # Cerramos la sesión de lectura antes de abrir las sesiones de reparación.
    session.close()
    return repair_projections(bind, settings)

