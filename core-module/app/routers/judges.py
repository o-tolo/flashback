## @file judges.py
# @brief Ruta administrativa de reversión auditable de decisiones del juez.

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

## @brief Router /admin/judge-decisions restringido a admin para operaciones que cambian la auditoría
# editorial.
router = APIRouter(prefix="/admin/judge-decisions", tags=["judges"],
                   dependencies=[Depends(require_role("admin"))])


## @brief Explica tanto la reversión registrada como el estado final de la pregunta.
# @details already_reverted permite reconocer reenvíos; reactivated y blocked_reason separan anular un juicio
# de volver a publicar la pregunta.
class RevertResponse(BaseModel):
    # reactivated informa del cambio efectivo; blocked_reason explica por qué revertir no basta para reactivar.
    # already_reverted distingue reenvíos inocuos mientras reverted mantiene el registro de auditoría.
    ## @brief ID de la decisión examinada.
    id: int
    ## @brief UUID de la pregunta a la que se aplica la reversión.
    question_id: str
    ## @brief Indica que el juicio quedó marcado como revertido sin eliminar su registro.
    reverted: bool
    ## @brief True si la decisión ya estaba revertida antes de esta petición.
    already_reverted: bool
    ## @brief Status editorial efectivo de la pregunta después de la operación.
    question_status: str
    ## @brief True únicamente cuando la operación cambia una pregunta no activa a active.
    reactivated: bool
    ## @brief Motivo de no reactivar: otra decisión, fuente no vigente o suspensión previa; None cuando no hay
    # bloqueo declarado.
    blocked_reason: str | None


## @brief Revierte una decisión preservando auditoría e historial de repaso.
# @details BEGIN IMMEDIATE mantiene coherentes juicio, pregunta y reparación de estado. Una fuente no vigente
# u otra decisión pueden impedir reactivar aunque se registre la reversión.
# @param decision_id ID de la decisión de juez cuya reversión se solicita.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return RevertResponse con resultado efectivo y posible blocked_reason.
# @exception HTTPException 404 si no existe la decisión.
# @exception HTTPException 409 si la validación de reactivación no puede satisfacerse.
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
