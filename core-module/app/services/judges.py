## @file judges.py
# @brief Registro de decisiones de calidad/dedup y reversión administrativa sin perder historial.

"""Decisiones reversibles sin borrar historial ni eludir otras suspensiones."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import JudgeDecision, Question, utcnow
from ..content_versions_v1 import payload_hash
from ..scheduler.base import Scheduler
from .mcq import validate_mcq
from .projection import project_document_questions
from .questions import question_document, question_source_is_current, repair_question_states

## @brief Veredictos negativos que retiran material del repaso: invalid, duplicate y dropped.
SUSPENDING_VERDICTS = ("invalid", "duplicate", "dropped")


## @brief Recupera las decisiones negativas de una pregunta que todavía tienen efecto.
# @details Filtra veredictos suspensivos no revertidos y ordena por created_at/ID para reconstruir la
# situación previa a una cadena de juicios.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question_id UUID textual estable de la pregunta afectada.
# @return Lista de JudgeDecision ordenada desde la más antigua.
def _open_suspensions(session: Session, question_id: str) -> list[JudgeDecision]:
    # Solo cuentan juicios negativos sin revertir; el orden recupera la suspensión original de una cadena.
    return list(session.scalars(select(JudgeDecision).where(
        JudgeDecision.question_id == question_id, JudgeDecision.reverted.is_(False),
        JudgeDecision.verdict.in_(SUSPENDING_VERDICTS),
    ).order_by(JudgeDecision.created_at, JudgeDecision.id)))


## @brief Registra un juicio y, si es negativo, suspende su pregunta.
# @details Conserva estado previo y huellas de payloads. Para dropped usa el alta activa que se habría creado;
# en suspensiones encadenadas propaga el estado anterior al primer juicio, sin borrar memoria ni logs.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question Pregunta persistida sobre la que se consulta procedencia o se aplica una decisión.
# @param kind qa para calidad o dedup para similitud entre preguntas.
# @param verdict Veredicto permitido por el pipeline; invalid/duplicate/dropped suspenden.
# @param reasoning Justificación textual que se conserva para inspeccionar la decisión posteriormente.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param related_question_id UUID de la pregunta comparada en dedup; None identifica juicios sin segunda
# pregunta.
# @return JudgeDecision añadido a la sesión, todavía sin commit.
def record_judge_decision(session: Session, question: Question, *, kind: str,
                          verdict: str, reasoning: str = "", job_id: int | None = None,
                          related_question_id: str | None = None) -> JudgeDecision:
    # status/source_suspended capturan qué restaurar; las huellas atan dedup a los dos payloads comparados.
    # Una suspensión del juez conserva pregunta, estado y logs, a diferencia de eliminar material definitivamente.
    status, source_suspended = question.status, question.source_suspended
    if verdict == "dropped":
        # El descarte automático impide un alta que de otro modo sería activa.
        status, source_suspended = "active", False
    elif status == "suspended" and not source_suspended:
        earlier = _open_suspensions(session, question.id)
        if earlier:
            # Propaga la situación anterior a la cadena de juicios negativos.
            status = earlier[0].previous_status or "active"
            source_suspended = bool(earlier[0].previous_source_suspended)
    decision = JudgeDecision(
        kind=kind, question_id=question.id, related_question_id=related_question_id,
        verdict=verdict, reasoning=reasoning, job_id=job_id,
        previous_status=status, previous_source_suspended=source_suspended,
        question_content_hash=payload_hash(question.payload),
        related_content_hash=payload_hash(session.get(Question, related_question_id).payload)
            if related_question_id is not None and session.get(Question, related_question_id) is not None else None,
    )
    session.add(decision)
    if verdict in SUSPENDING_VERDICTS:
        question.status = "suspended"
        question.source_suspended = False
    return decision


## @brief Anula de forma idempotente el efecto de una decisión sin borrar su auditoría.
# @details Comprueba otras suspensiones, estado anterior, MCQ y vigencia de la fuente antes de reactivar. Una
# reversión dedup ancla ambas huellas al contenido aprobado; repara estado ausente y programa proyección solo
# cuando procede.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param decision Registro auditable del juicio cuyo efecto puede revertirse sin eliminarlo.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return Diccionario con id, question_id, reverted, already_reverted, question_status, reactivated y
# blocked_reason.
# @exception ValueError si la pregunta desapareció o su tipo/payload no permiten reactivación.
# @note El llamador confirma o revierte todo el cambio en su propia transacción.
def revert_judge_decision(session: Session, decision: JudgeDecision,
                          settings: Settings, scheduler: Scheduler) -> dict:
    question = session.get(Question, decision.question_id)
    if question is None:
        raise ValueError("la pregunta de la decisión ya no existe")
    previous_status = question.status
    already_reverted = decision.reverted
    # blocked_reason distingue otras decisiones, fuente ausente y suspensión previa sin borrar la auditoría.
    # already_reverted convierte reenvíos de la reversión en una operación inocua.
    blocked_reason = None
    if not already_reverted:
        if decision.kind == "dedup" and decision.verdict in SUSPENDING_VERDICTS:
            decision.question_content_hash = payload_hash(question.payload)
            related = session.get(Question, decision.related_question_id) if decision.related_question_id else None
            decision.related_content_hash = payload_hash(related.payload) if related else None
        if decision.verdict in SUSPENDING_VERDICTS and question.status == "suspended":
            others = [item for item in _open_suspensions(session, question.id) if item.id != decision.id]
            if others:
                blocked_reason = "another_decision"
            else:
                restore_status = decision.previous_status or "active"
                restore_source = bool(decision.previous_source_suspended)
                if restore_status == "active" or restore_source:
                    if question.type != "mcq":
                        raise ValueError("no se puede reactivar un tipo de pregunta no compatible")
                    validate_mcq(question.payload, settings)
                    if question_source_is_current(session, question):
                        question.status = "active"
                        question.source_suspended = False
                    else:
                        question.source_suspended = True
                        blocked_reason = "source_not_current"
                else:
                    question.status = restore_status
                    question.source_suspended = restore_source
                    blocked_reason = "previous_suspension"
        decision.reverted = True
        decision.reverted_at = utcnow()
        if question.status == "active":
            repair_question_states(session, scheduler, [question.id])
        if question.status != previous_status:
            document = question_document(session, question)
            if document is not None:
                project_document_questions(session, document, settings)
    return {
        "id": decision.id, "question_id": question.id, "reverted": decision.reverted,
        "already_reverted": already_reverted, "question_status": question.status,
        "reactivated": previous_status != "active" and question.status == "active",
        "blocked_reason": blocked_reason,
    }


## @brief Comprueba si una reversión explícita protege esta pareja de otra deduplicación.
# @details Busca decisiones negativas dedup revertidas en ambas orientaciones. expected alinea las huellas
# actuales con el orden guardado; editar cualquiera de los dos contenidos elimina la exención.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question Pregunta persistida sobre la que se consulta procedencia o se aplica una decisión.
# @param related Segunda pregunta cuya huella se compara con la de la decisión revertida.
# @return True solo si existe una pareja/versiones aprobada que coincide exactamente.
def dedup_pair_is_exempt(session, question, related):
    """Una reversión explícita solo protege la pareja y el contenido aprobados."""
    from sqlalchemy import or_, and_
    rows = session.scalars(select(JudgeDecision).where(JudgeDecision.kind == "dedup",
        JudgeDecision.reverted.is_(True), JudgeDecision.verdict.in_(["duplicate", "dropped"]),
        or_(and_(JudgeDecision.question_id == question.id, JudgeDecision.related_question_id == related.id),
            and_(JudgeDecision.question_id == related.id, JudgeDecision.related_question_id == question.id))))
    current, other = payload_hash(question.payload), payload_hash(related.payload)
    # La pareja se busca en ambas orientaciones; expected alinea las huellas con el orden guardado en la decisión.
    # Editar cualquiera de los payloads invalida la exención y permite reevaluar la similitud.
    for decision in rows:
        expected = (current, other) if decision.question_id == question.id else (other, current)
        if (decision.question_content_hash, decision.related_content_hash) == expected:
            return True
    return False
