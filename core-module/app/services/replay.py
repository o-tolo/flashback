## @file replay.py
# @brief Reconstrucción versionada del progreso y checkpoints para estados heredados.
# @details El replay aplica ratings persistidos en un orden definido por el
# llamador y rechaza versiones incompatibles. Una base heredada conserva el
# estado no reproducible y excluye los eventos absorbidos hasta su corte inclusivo.
# @note Crear una base hace flush de la sesión; el módulo no realiza commit.
"""Replay versionado y checkpoints conservadores para progreso heredado."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import QuestionState, RATING_VALUES, ReviewLog, ReviewReplayBase, utcnow
from ..scheduler.base import CardState, Scheduler
from ..scheduler.fsrs import FSRSScheduler

## @brief Nombres de los campos de CardState que se copian desde el estado persistido.
# @details Se construye al importar el módulo a partir de __dataclass_fields__,
# conservando su orden. Incluye stability, difficulty, due, state, reps, lapses y
# last_review del contrato actual, sin incorporar otros atributos del modelo ORM.
# @note Tupla de cadenas con los nombres declarados por la dataclass CardState.
# @note No contiene valores de una pregunta ni accede a la base de datos; no hay commit.
STATE_FIELDS = tuple(CardState.__dataclass_fields__)


## @brief Error de replay ante una versión histórica de planificador incompatible.
# @details Especializa ValueError sin añadir comportamiento. replay_logs lo lanza
# antes de aplicar un evento cuya scheduler_version difiere de scheduler.version,
# o de FSRSScheduler.version cuando falta ese atributo en el planificador recibido.
# La comprobación no selecciona automáticamente un evaluador de otra versión.
# @note Al instanciarla, excepción ReplayVersionError con los argumentos de ValueError.
# @note Señala la imposibilidad de continuar esa reproducción; no realiza rollback ni commit.
class ReplayVersionError(ValueError):
    pass


## @brief Copia los campos de planificación de una fila a un valor CardState.
# @details Lee con getattr cada nombre de STATE_FIELDS y lo pasa al constructor.
# La copia permite comparar el estado persistido con reconstrucciones sin asignar
# nuevos valores a la fila; no comprueba rangos ni normaliza sus fechas.
# @param row Fila QuestionState que aporta los campos del contrato CardState.
# @return Nueva instancia CardState con los valores de los campos leídos de row.
# @exception AttributeError Si row no proporciona alguno de los campos esperados.
# @note No modifica row, no persiste el resultado y no realiza commit.
def read_state(row: QuestionState) -> CardState:
    return CardState(**{name: getattr(row, name) for name in STATE_FIELDS})


## @brief Reproduce una secuencia de eventos usando sus ratings y versiones persistidos.
# @details Parte de state o de CardState() y recorre logs en el orden recibido.
# Antes de cada transición exige que scheduler_version coincida con la versión
# del planificador; usa FSRSScheduler.version si scheduler carece de version.
# Convierte log.rating mediante RATING_VALUES y llama a scheduler.schedule con
# el estado acumulado y log.reviewed_at. No recalcula el rating desde correct o
# elapsed_ms, ni ordena o elimina duplicados de la secuencia suministrada.
# @param logs Iterable de eventos ordenados por el llamador, con versión, rating y fecha.
# @param scheduler Planificador encargado de aplicar cada transición de estado.
# @param state Checkpoint inicial opcional; None inicia una tarjeta nueva.
# @return CardState resultante de la última transición; sin eventos, el checkpoint
# recibido o un CardState nuevo si no se proporcionó ninguno.
# @exception ReplayVersionError Si un evento exige una versión distinta de la disponible.
# @exception KeyError Si un rating persistido no existe en RATING_VALUES.
# @exception TypeError Si el planificador necesita comparar fechas con zonas incompatibles.
# @note No escribe filas ni hace commit. Los demás errores de schedule se propagan
# y los efectos sobre el estado recibido dependen de la implementación del planificador.
def replay_logs(logs, scheduler: Scheduler, state: CardState | None = None) -> CardState:
    state = state or CardState()
    for log in logs:
        # Una nueva versión exige conservar aquí el evaluador anterior.
        if log.scheduler_version != getattr(scheduler, "version", FSRSScheduler.version):
            raise ReplayVersionError("versión histórica de Scheduler no disponible")
        state = scheduler.schedule(state, RATING_VALUES[log.rating], log.reviewed_at)
    return state


## @brief Recupera el historial de una pregunta con el orden canónico de reproducción.
# @details Filtra ReviewLog por question_id y ordena primero por reviewed_at y
# después por id ascendente. El UUID persistido deshace los empates de fecha de
# manera estable, aunque el orden de recepción por el servidor sea diferente.
# @param session Sesión SQLAlchemy usada para consultar los eventos persistidos.
# @param question_id Identificador de la pregunta cuyo historial se solicita.
# @return Lista de ReviewLog ordenada por (reviewed_at, id), vacía si no hay eventos.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla la consulta o su ejecución en la sesión.
# @note No comprueba que exista la pregunta ni modifica sus eventos; no hace commit.
def logs_for(session: Session, question_id: str) -> list[ReviewLog]:
    return list(session.scalars(select(ReviewLog).where(
        ReviewLog.question_id == question_id).order_by(ReviewLog.reviewed_at, ReviewLog.id)))


## @brief Conserva como checkpoint el progreso heredado que el historial no reproduce.
# @details Devuelve inmediatamente la base existente para row.question_id. Si no
# existe, copia row a current y calcula dos reconstrucciones desde una tarjeta
# nueva: ordered usa (reviewed_at, id), y arrival usa (received_at, id) para
# reproducir el orden de llegada heredado. Calcula ambas antes de comparar; si
# cualquiera coincide exactamente con current, no crea una base y devuelve None.
# Si ninguna coincide, preserva current y fija cutoff al máximo entre las fechas
# reviewed_at de los eventos y current.last_review, usando datetime.min cuando
# falta esta última. Si el máximo sigue siendo datetime.min, usa utcnow().
# Serializa due y last_review como ISO o None y guarda un ReviewReplayBase con
# through_at=cutoff y reason=legacy_state_not_reproducible. El corte absorbe toda
# la historia hasta ese instante; los replays posteriores solo aplican fechas mayores.
# @param session Sesión usada para buscar la base, leer eventos y añadir el checkpoint.
# @param row Estado QuestionState cuyo progreso existente se pretende conservar.
# @param scheduler Planificador compatible con las versiones de los eventos disponibles.
# @return ReviewReplayBase existente o recién añadida y enviada mediante flush;
# None si el estado coincide con alguna de las dos reconstrucciones calculadas.
# @exception ReplayVersionError Si alguna reconstrucción encuentra una versión incompatible,
# incluso antes de poder decidir si el estado necesita un checkpoint.
# @exception KeyError Si algún rating del historial no pertenece a RATING_VALUES.
# @exception TypeError Si la ordenación, el replay o el máximo del corte comparan
# fechas incompatibles, por ejemplo datetime con y sin zona horaria.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla una lectura o el flush del checkpoint.
# @note No inventa eventos ni reemplaza row. session.add y session.flush pueden
# enviar también otros cambios pendientes de la sesión; no realiza commit ni rollback.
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
    # No inventar reseñas desaparecidas ni reemplazar progreso importado.
    cutoff = max([log.reviewed_at for log in logs] + [current.last_review or datetime.min])
    # cutoff delimita la historia absorbida; el checkpoint solo permite añadir reseñas estrictamente posteriores.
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
# @details Obtiene logs en orden (reviewed_at, id) y busca su ReviewReplayBase.
# Sin base reproduce todo el historial desde CardState(). Con base copia state,
# deserializa due y last_review con datetime.fromisoformat cuando tienen valor
# y construye el CardState inicial. Solo reproduce eventos con reviewed_at
# estrictamente mayor que through_at: también excluye los empates con el corte,
# cualquiera que sea su id. La versión se comprueba en los eventos que se aplican.
# @param session Sesión utilizada para leer el historial y el checkpoint de la pregunta.
# @param question_id Identificador de la pregunta que se desea reconstruir.
# @param scheduler Planificador que aplica los ratings persistidos compatibles.
# @return CardState reconstruido; sin base ni eventos devuelve una tarjeta nueva,
# y sin eventos posteriores al corte devuelve el estado deserializado de la base.
# @exception ReplayVersionError Si un evento que debe aplicarse exige otra versión.
# @exception KeyError Si faltan las fechas esperadas del checkpoint o un rating aplicable
# no existe en RATING_VALUES.
# @exception ValueError Si una fecha textual del checkpoint no es ISO interpretable.
# @exception TypeError Si los valores del checkpoint no permiten crear CardState,
# deserializar sus fechas o comparar las fechas de los eventos con through_at.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla la lectura de eventos o de la base.
# @note No normaliza las zonas de las fechas deserializadas ni actualiza QuestionState;
# no crea checkpoints, no comprueba la existencia de la pregunta y no hace commit.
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
