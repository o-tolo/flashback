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

router = APIRouter(prefix="/admin/integrity", tags=["integrity"],
                   dependencies=[Depends(require_role("admin"))])


@router.get("/question-states")
def question_states(session: Session = Depends(get_session)):
    """Preguntas activas o con historial que carecen de estado de repaso."""
    missing = questions_missing_state(session)
    return {"missing_count": len(missing), "questions": [
        {"id": q.id, "status": q.status, "has_history": session.scalar(
            select(ReviewLog.id).where(ReviewLog.question_id == q.id).limit(1)) is not None}
        for q in missing
    ]}


@router.post("/question-states/repair")
def repair_states(session: Session = Depends(get_session), scheduler: Scheduler = Depends(get_scheduler)):
    """Crea solo estados ausentes; reconstruye el progreso desde los logs ordenados."""
    session.execute(text("BEGIN IMMEDIATE"))
    repaired = repair_question_states(session, scheduler)
    session.commit()
    return {"repaired": repaired, "missing_count": len(questions_missing_state(session))}


@router.get("/projections")
def projections(session: Session = Depends(get_session)):
    pending = session.scalars(select(Document).where(Document.projection_dirty.is_(True))).all()
    return {"pending_count": len(pending), "documents": [
        {"id": doc.id, "relative_path": doc.relative_path, "error": doc.projection_error}
        for doc in pending
    ]}


@router.post("/projections/repair")
def repair_files(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    """Reintenta únicamente proyecciones confirmadas que siguen pendientes."""
    bind = session.get_bind()
    session.close()
    return repair_projections(bind, settings)


@router.get("/artifacts")
def artifacts(session: Session = Depends(get_session)):
    rows = session.scalars(select(GeneratedArtifact).where(GeneratedArtifact.projection_dirty.is_(True))).all()
    return {"pending_count": len(rows), "artifacts": [{"id": a.id, "kind": a.kind,
            "relative_path": a.relative_path, "error": a.projection_error} for a in rows]}


@router.post("/artifacts/repair")
def repair_generated(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    from ..services.artifacts import repair_artifacts
    bind = session.get_bind()
    session.close()
    return repair_artifacts(bind, settings)
