"""Reversión administrativa de juicios registrados."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..models import JudgeDecision
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.judges import revert_judge_decision

router = APIRouter(prefix="/admin/judge-decisions", tags=["judges"],
                   dependencies=[Depends(require_role("admin"))])


class RevertResponse(BaseModel):
    id: int
    question_id: str
    reverted: bool
    already_reverted: bool
    question_status: str
    reactivated: bool
    blocked_reason: str | None


@router.post("/{decision_id}/revert", response_model=RevertResponse,
             responses={404: {"description": "Decisión inexistente"},
                        409: {"description": "La pregunta no admite reactivación"}})
def revert_decision(decision_id: int, session: Session = Depends(get_session),
                    settings: Settings = Depends(get_settings),
                    scheduler: Scheduler = Depends(get_scheduler)):
    """Revierte una decisión sin borrar el registro; solo reactiva fuentes vigentes."""
    session.execute(text("BEGIN IMMEDIATE"))
    decision = session.get(JudgeDecision, decision_id)
    if decision is None:
        raise HTTPException(404, "decisión de juez inexistente")
    try:
        outcome = revert_judge_decision(session, decision, settings, scheduler)
        session.commit()
    except ValueError as exc:
        session.rollback()
        raise HTTPException(409, str(exc)) from exc
    return outcome
