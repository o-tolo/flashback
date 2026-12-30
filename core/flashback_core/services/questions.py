## @file questions.py
# @brief Alta de preguntas repasables, procedencia y reparación conservadora de estados ausentes.

"""Alta atómica y reparación idempotente del estado de repaso."""

import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Document, DocumentChunk, Question, QuestionState, RATING_VALUES, ReviewLog
from ..scheduler.base import CardState, Scheduler


## @brief Comprueba fase, contadores y rangos numéricos de un estado de repaso.
# @details Exige una fase conocida, reps >= 0, 0 <= lapses <= reps y estabilidad y dificultad finitas dentro
# de sus rangos.
# @param state Estado FSRS o snapshot que se valida o usa como punto de partida del cálculo.
# @return False para None o valores fuera de esos rangos; True si pasan el filtro.
# @note No comprueba coherencia completa entre fase, fechas y repeticiones; la selección añade sus reglas
# temporales antes de admitir una pregunta en el plan.
def review_state_is_valid(state) -> bool:
    # Comprobamos la fase, los contadores y los rangos numéricos mediante un acceso común a filas y dict.
    if state is None:
        return False
    get = state.get if isinstance(state, dict) else lambda key: getattr(state, key)
    return (get("state") in ("new", "learning", "review", "relearning")
            and get("reps") >= 0 and 0 <= get("lapses") <= get("reps")
            and math.isfinite(get("stability")) and get("stability") >= 0
            and math.isfinite(get("difficulty")) and 0 <= get("difficulty") <= 10)


## @brief Crea conjuntamente una pregunta y su estado inicial de memoria.
# @details Asocia el QuestionState inicial y hace flush para obtener la identidad de ambas filas.
# @param session Sesión donde se añaden la pregunta y su QuestionState.
# @param values Campos del modelo Question: curso, procedencia, tipo, payload y status admitidos por el
# llamador.
# @return Question añadido a la sesión con su QuestionState inicial.
# @note No valida el payload MCQ ni confirma la transacción; el pipeline debe validar primero.
def create_reviewable_question(session: Session, **values) -> Question:
    # Creamos la pregunta y su estado inicial antes de hacer flush.
    question = Question(**values)
    question.state = QuestionState(**vars(CardState()))
    session.add(question)
    session.flush()
    return question


## @brief Resuelve el documento de procedencia de una pregunta.
# @details Busca el documento del chunk; si la pregunta no tiene chunk, utiliza source_document_id.
# @param session Sesión para buscar el chunk y el documento de procedencia.
# @param question Pregunta cuyo contenido, estado o procedencia se consulta.
# @return Document asociado o None si la procedencia no se puede resolver.
def question_document(session: Session, question: Question) -> Document | None:
    if question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        return chunk.document if chunk is not None else None
    return session.get(Document, question.source_document_id) if question.source_document_id is not None else None


## @brief Comprueba que la fuente sigue disponible y pertenece a la pregunta.
# @details Comprueba que el documento sigue presente y pertenece al curso, y que el chunk asociado no está
# retirado.
# @param session Sesión para comprobar documento, curso y vigencia del fragmento.
# @param question Pregunta cuyo contenido, estado o procedencia se consulta.
# @return True cuando la fuente cumple todas las comprobaciones; False en caso contrario.
def question_source_is_current(session: Session, question: Question) -> bool:
    document = question_document(session, question)
    if document is None or document.deleted_at is not None or document.course_id != question.course_id:
        return False
    if question.source_document_id is not None and question.source_document_id != document.id:
        return False
    if question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        return chunk is not None and chunk.retired_at is None
    return True


## @brief Localiza preguntas que necesitan un estado y todavía no lo tienen.
# @details Hace flush y busca preguntas sin QuestionState que estén activas o tengan logs.
# @param session Sesión para buscar preguntas sin estado y comprobar su historial.
# @return Lista de Question sin QuestionState, ordenada por UUID.
def questions_missing_state(session: Session) -> list[Question]:
    session.flush()
    history = select(ReviewLog.id).where(ReviewLog.question_id == Question.id).exists()
    # Incluimos preguntas activas o con historial que todavía no tienen estado.
    return list(session.scalars(select(Question).where(
        ~select(QuestionState.question_id).where(QuestionState.question_id == Question.id).exists(),
        or_(Question.status == "active", history),
    ).order_by(Question.id)))


## @brief Reconstruye únicamente estados ausentes sin sobrescribir progreso existente.
# @details Aplica replay_question a los estados ausentes y hace flush de las nuevas filas, conservando los
# estados existentes.
# @param session Sesión donde se crean los estados reconstruidos.
# @param scheduler Planificador FSRS que calcula las transiciones de memoria.
# @param question_ids UUID que restringen la operación; None permite procesar todas las preguntas elegibles.
# @return Número de estados creados.
# @exception ReplayVersionError si un histórico requiere un evaluador no disponible.
def repair_question_states(session: Session, scheduler: Scheduler,
                           question_ids: list[str] | None = None) -> int:
    # Reconstruimos solo los estados ausentes de las preguntas seleccionadas.
    missing = [question for question in questions_missing_state(session)
               if question_ids is None or question.id in question_ids]
    for question in missing:
        from .replay import replay_question
        state = replay_question(session, question.id, scheduler)
        question.state = QuestionState(**vars(state))
        from .replay import logs_for, unlock_progress
        question.state.unlocked_at, question.state.last_correct = unlock_progress(logs_for(session, question.id))
    session.flush()
    return len(missing)
