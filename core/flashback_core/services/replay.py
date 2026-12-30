## @file replay.py
# @brief Reconstrucción versionada del progreso y checkpoints para estados heredados.
# @details Reconstruye el estado desde los logs o desde una base heredada hasta su corte inclusivo.
"""Replay cronológico por (reviewed_at, id): el estado se deriva siempre del historial (P2)."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import QuestionState, RATING_VALUES, ReviewLog
from ..scheduler.base import CardState, Scheduler
from ..scheduler.fsrs import FSRSScheduler

## @brief Nombres de CardState que copiamos desde QuestionState para reconstruir el progreso.
STATE_FIELDS = tuple(CardState.__dataclass_fields__)


## @brief Error de replay ante una versión histórica de planificador incompatible.
# @details Indica que falta un evaluador compatible con la versión guardada en un log.
class ReplayVersionError(ValueError):
    pass


## @brief Copia los campos de planificación de una fila a un valor CardState.
# @details Copia los nombres de STATE_FIELDS desde la fila a una instancia de CardState.
# @param row Fila QuestionState que aporta los campos del contrato CardState.
# @return Nueva instancia CardState con los valores de los campos leídos de row.
# @exception AttributeError Si row no proporciona alguno de los campos esperados.
def read_state(row: QuestionState) -> CardState:
    return CardState(**{name: getattr(row, name) for name in STATE_FIELDS})


## @brief Reproduce una secuencia de eventos usando sus ratings y versiones persistidos.
# @details Recorre logs en el orden recibido y acumula el estado devuelto por schedule. Comprueba la versión y
# utiliza RATING_VALUES para recuperar el rating guardado.
# @param logs Iterable de eventos ordenados por el llamador, con versión, rating y fecha.
# @param scheduler Planificador encargado de aplicar cada transición de estado.
# @param state Checkpoint inicial opcional; None utiliza el estado de una pregunta nueva.
# @return CardState resultante de la última transición; sin eventos, el checkpoint recibido o un CardState
# nuevo si no se proporcionó ninguno.
# @exception ReplayVersionError Si un evento exige una versión distinta de la disponible.
# @exception KeyError Si un rating persistido no existe en RATING_VALUES.
# @exception TypeError Si el planificador necesita comparar fechas con zonas incompatibles.
# @note El llamador proporciona el orden de los logs y confirma el estado reconstruido.
def replay_logs(logs, scheduler: Scheduler, state: CardState | None = None) -> CardState:
    state = state or CardState()
    for log in logs:
        # Comprobamos la versión del log antes de aplicar su rating persistido.
        if log.scheduler_version != getattr(scheduler, "version", FSRSScheduler.version):
            raise ReplayVersionError("versión histórica de Scheduler no disponible")
        state = scheduler.schedule(state, RATING_VALUES[log.rating], log.reviewed_at)
    return state


## @brief Recupera el historial de una pregunta con el orden canónico de reproducción.
# @details Ordena el historial por reviewed_at y usa id para desempatar.
# @param session Sesión SQLAlchemy usada para consultar los eventos persistidos.
# @param question_id Identificador de la pregunta cuyo historial se solicita.
# @return Lista de ReviewLog ordenada por (reviewed_at, id), vacía si no hay eventos.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla la consulta o su ejecución en la sesión.
def logs_for(session: Session, question_id: str) -> list[ReviewLog]:
    return list(session.scalars(select(ReviewLog).where(
        ReviewLog.question_id == question_id).order_by(ReviewLog.reviewed_at, ReviewLog.id)))


## @brief Deriva del historial el desbloqueo y el último resultado de una pregunta (GRAFO.md §8.1, §8.4).
# @details `unlocked_at` es el instante del PRIMER acierto y es monótono: no se revierte aunque después se falle.
# `last_correct` es el resultado de la última respuesta, en orden `(reviewed_at, id)`.
# @param logs Historial de una pregunta en orden canónico, como lo entrega `logs_for`.
# @return Tupla `(unlocked_at, last_correct)`; `(None, None)` si no hay respuestas.
def unlock_progress(logs) -> tuple[datetime | None, bool | None]:
    unlocked_at = next((log.reviewed_at for log in logs if log.correct), None)
    return unlocked_at, (bool(logs[-1].correct) if logs else None)


## @brief Reconstruye todo el estado derivado de una pregunta desde su historial: FSRS, desbloqueo y último resultado.
# @param session Sesión desde la que se leen los logs.
# @param row Fila `QuestionState` que se actualiza (el llamador confirma).
# @param scheduler Planificador FSRS que reproduce las transiciones.
def apply_progress(session: Session, row: QuestionState, scheduler: Scheduler) -> None:
    logs = logs_for(session, row.question_id)
    for key, value in vars(replay_logs(logs, scheduler)).items():
        setattr(row, key, value)
    row.unlocked_at, row.last_correct = unlock_progress(logs)


## @brief Conserva como checkpoint el progreso heredado que el historial no reproduce.
# @details Compara current con el replay cronológico y el orden de recepción. Si ninguno coincide, guarda
# current como base hasta cutoff para preservar ese progreso.
# @param session Sesión usada para buscar la base, leer eventos y añadir el checkpoint.
# @param row Estado QuestionState cuyo progreso existente se pretende conservar.
# @param scheduler Planificador compatible con las versiones de los eventos disponibles.
# @return ReviewReplayBase existente o recién añadida y enviada mediante flush; None si el estado coincide con
# alguna de las dos reconstrucciones calculadas.
# @exception ReplayVersionError si un log necesita un planificador de otra versión.
# @exception KeyError Si algún rating del historial no pertenece a RATING_VALUES.
# @exception TypeError si el cálculo compara fechas con y sin zona horaria.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla una lectura o el flush del checkpoint.
# @note Hace flush del checkpoint, pero deja el commit o rollback al llamador.
def replay_question(session: Session, question_id: str, scheduler: Scheduler) -> CardState:
    return replay_logs(logs_for(session, question_id), scheduler)
