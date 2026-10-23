## @file questions.py
# @brief Alta de preguntas repasables, procedencia y reparación conservadora de estados ausentes.

"""Alta atómica y reparación idempotente del estado de repaso."""

import math

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..models import Document, DocumentChunk, Question, QuestionState, RATING_VALUES, ReviewLog
from ..scheduler.base import CardState, Scheduler


## @brief Comprueba fase, contadores y rangos numéricos de un estado de repaso.
# @details Admite filas ORM y dict mediante un acceso común. Exige fase conocida, reps no negativo,
# 0<=lapses<=reps, estabilidad finita no negativa y dificultad finita entre cero y diez.
# @param state Estado FSRS o snapshot que se valida o usa como punto de partida del cálculo.
# @return False para None o valores fuera de esos rangos; True si pasan el filtro.
# @note No comprueba coherencia completa entre fase, fechas y repeticiones; la selección añade sus reglas
# temporales antes de admitir una pregunta en el plan.
def review_state_is_valid(state) -> bool:
    # Admite filas ORM y snapshots dict; valida fase, contadores y rangos numéricos finitos.
    # reps/lapses mantienen coherencia y estabilidad/dificultad aceptan cero para preguntas todavía nuevas.
    if state is None:
        return False
    get = state.get if isinstance(state, dict) else lambda key: getattr(state, key)
    return (get("state") in ("new", "learning", "review", "relearning")
            and get("reps") >= 0 and 0 <= get("lapses") <= get("reps")
            and math.isfinite(get("stability")) and get("stability") >= 0
            and math.isfinite(get("difficulty")) and 0 <= get("difficulty") <= 10)


## @brief Crea conjuntamente una pregunta y su estado inicial de memoria.
# @details Asocia un QuestionState con los valores iniciales de CardState y hace flush para asignar identidad
# sin esperar al commit; así no publica un alta activa sin estado.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param values Campos del modelo Question: curso, procedencia, tipo, payload y status admitidos por el
# llamador.
# @return Question añadido a la sesión con su QuestionState inicial.
# @note No valida el payload MCQ ni confirma la transacción; el pipeline debe validar primero.
def create_reviewable_question(session: Session, **values) -> Question:
    # Pregunta y estado inicial nacen en la misma transacción para que un alta activa sea inmediatamente repasable.
    question = Question(**values)
    question.state = QuestionState(**vars(CardState()))
    session.add(question)
    session.flush()
    return question


## @brief Resuelve el documento de procedencia de una pregunta.
# @details Si existe chunk_id busca ese fragmento y usa su documento; no sustituye un vínculo a chunk roto por
# otra procedencia. Solo sin chunk usa source_document_id.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question Pregunta persistida sobre la que se consulta procedencia o se aplica una decisión.
# @return Document asociado o None si la procedencia no se puede resolver.
def question_document(session: Session, question: Question) -> Document | None:
    # La procedencia del chunk prevalece; source_document_id resuelve preguntas importadas sin fragmento asociado.
    if question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        return chunk.document if chunk is not None else None
    return session.get(Document, question.source_document_id) if question.source_document_id is not None else None


## @brief Comprueba que la fuente sigue disponible y pertenece a la pregunta.
# @details Exige documento presente y curso coincidente; si source_document_id existe debe coincidir. Un
# vínculo a chunk también requiere un fragmento no retirado.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question Pregunta persistida sobre la que se consulta procedencia o se aplica una decisión.
# @return True cuando la fuente cumple todas las comprobaciones; False en caso contrario.
def question_source_is_current(session: Session, question: Question) -> bool:
    # Restaurar exige documento presente, curso coincidente y, si existe chunk, que no esté retirado.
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
# @details Hace flush antes de consultar. Incluye preguntas activas y también suspendidas con historial;
# excluye descartes sin repaso para no inventar progreso ni estados innecesarios.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Lista de Question sin QuestionState, ordenada por UUID.
def questions_missing_state(session: Session) -> list[Question]:
    session.flush()
    history = select(ReviewLog.id).where(ReviewLog.question_id == Question.id).exists()
    # Se reparan activas o preguntas con reseñas; un descarte suspendido y nunca respondido no necesita estado nuevo.
    return list(session.scalars(select(Question).where(
        ~select(QuestionState.question_id).where(QuestionState.question_id == Question.id).exists(),
        or_(Question.status == "active", history),
    ).order_by(Question.id)))


## @brief Reconstruye únicamente estados ausentes sin sobrescribir progreso existente.
# @details Filtra las preguntas elegibles con question_ids si se proporcionó y usa replay_question, que
# conserva ratings, versión y checkpoint. Asocia el estado reconstruido y hace flush sin commit.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @param question_ids UUID que restringen la operación; None permite procesar todas las preguntas elegibles.
# @return Número de estados creados.
# @exception ReplayVersionError si un histórico requiere un evaluador no disponible.
def repair_question_states(session: Session, scheduler: Scheduler,
                           question_ids: list[str] | None = None) -> int:
    # question_ids restringe la reparación al lote solicitado; los estados existentes nunca se sobrescriben aquí.
    # El replay compartido reconstruye los ausentes respetando versiones y checkpoints de progreso heredado.
    missing = [question for question in questions_missing_state(session)
               if question_ids is None or question.id in question_ids]
    for question in missing:
        from .replay import replay_question
        state = replay_question(session, question.id, scheduler)
        question.state = QuestionState(**vars(state))
    session.flush()
    return len(missing)
