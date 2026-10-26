## @file replay.py
# @brief Reconstrucción versionada del progreso y checkpoints para estados heredados.
# @details Reconstruye el estado desde los logs o desde una base heredada hasta su corte inclusivo.
"""Replay versionado y checkpoints conservadores para progreso heredado."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import QuestionState, RATING_VALUES, ReviewLog, ReviewReplayBase, utcnow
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
def ensure_legacy_base(session: Session, row: QuestionState, scheduler: Scheduler) -> ReviewReplayBase | None:
    base = session.get(ReviewReplayBase, row.question_id)
    if base is not None:
        return base
    logs = logs_for(session, row.question_id)
    current = read_state(row)
    ordered = replay_logs(logs, scheduler)
    arrival = replay_logs(sorted(logs, key=lambda log: (log.received_at, log.id)), scheduler)
    if current == ordered or current == arrival:
        return None
    # Conservamos current si los logs disponibles no permiten reconstruir su progreso.
    cutoff = max([log.reviewed_at for log in logs] + [current.last_review or datetime.min])
    # Fijamos cutoff en el último instante absorbido por el checkpoint.
    if cutoff == datetime.min:
        cutoff = utcnow()
    values = vars(current).copy()
    for key in ("due", "last_review"):
        values[key] = values[key].isoformat() if values[key] else None
    base = ReviewReplayBase(question_id=row.question_id, state=values, through_at=cutoff,
                            reason="legacy_state_not_reproducible")
    session.add(base)
    session.flush()
    return base


## @brief Reconstruye el estado de una pregunta respetando su checkpoint heredado.
# @details Parte del estado inicial o del checkpoint existente y aplica solo los logs posteriores a
# through_at.
# @param session Sesión utilizada para leer el historial y el checkpoint de la pregunta.
# @param question_id Identificador de la pregunta que se desea reconstruir.
# @param scheduler Planificador que aplica los ratings persistidos compatibles.
# @return Estado reconstruido; sin eventos devuelve el checkpoint o el estado inicial de una pregunta nueva.
# @exception ReplayVersionError Si un evento que debe aplicarse exige otra versión.
# @exception KeyError Si faltan las fechas esperadas del checkpoint o un rating aplicable no existe en
# RATING_VALUES.
# @exception ValueError Si una fecha textual del checkpoint no es ISO interpretable.
# @exception TypeError si los valores del checkpoint o sus fechas no son compatibles.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla la lectura de eventos o de la base.
# @note El llamador guarda el CardState reconstruido en QuestionState y confirma los cambios.
def replay_question(session: Session, question_id: str, scheduler: Scheduler) -> CardState:
    logs = logs_for(session, question_id)
    base = session.get(ReviewReplayBase, question_id)
    if base is None:
        return replay_logs(logs, scheduler)
    values = base.state.copy()
    for key in ("due", "last_review"):
        values[key] = datetime.fromisoformat(values[key]) if values[key] else None
    return replay_logs([log for log in logs if log.reviewed_at > base.through_at],
                       scheduler, CardState(**values))
