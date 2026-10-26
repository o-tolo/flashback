## @file reviews.py
# @brief Incorporación idempotente de respuestas offline y rachas basadas en días locales.

"""Reseñas por lotes, idempotentes (decisión 21) + mapeo MCQ→FSRS (decisión 23)
y racha contra la zona horaria del usuario (decisión 22)."""

from dataclasses import dataclass
from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import QuestionState, ReviewLog, RATING_VALUES, utcnow
from ..scheduler.base import CardState, Scheduler
from .replay import ensure_legacy_base, replay_question


## @brief Traduce acierto y tiempo de respuesta al rating que se guardará en el log.
# @details Un fallo da again. En aciertos, los umbrales de tiempo separan easy, good y hard.
# @param correct Indica si la respuesta coincide con la solución, antes de mapearla a una valoración FSRS.
# @param elapsed_ms Milisegundos empleados en responder una pregunta; no representan duración de sesión.
# @param settings Umbrales fsrs_fast_ms y fsrs_slow_ms para valorar los aciertos.
# @return Cadena again, hard, good o easy.
def map_rating(correct: bool, elapsed_ms: int, settings: Settings) -> str:
    if not correct:
        return "again"
    if elapsed_ms > settings.fsrs_slow_ms:
        return "hard"
    if elapsed_ms < settings.fsrs_fast_ms:
        return "easy"
    return "good"


## @brief Resultado individual que permite gestionar la outbox del cliente.
# @details Asocia el resultado a su UUID para confirmar, archivar o conservar la respuesta local.
@dataclass
class ReviewOutcome:
    ## @brief UUID de la entrada de la outbox a la que corresponde este resultado.
    review_id: str
    ## @brief applied, duplicate, unknown_question o conflict; indica qué efecto semántico tuvo la entrada.
    status: str  # "applied" | "duplicate" | "unknown_question" | "conflict"
    ## @brief True permite retirar/archivar la entrada; False exige conservar el conflicto para resolverlo.
    acknowledged: bool = True
    ## @brief Indica si procede reintentar automáticamente; los resultados semánticos de este servicio usan
    # False.
    retryable: bool = False
    ## @brief Código opcional de conflicto, como uuid_payload_mismatch o legacy_before_checkpoint.
    reason: str | None = None


## @brief Normaliza un instante al formato UTC histórico de SQLite.
# @details Convierte dt a UTC y retira tzinfo; si ya es naive, lo conserva.
# @param dt Instante original de una respuesta, normalmente ya validado como fecha con zona.
# @return datetime sin tzinfo que representa UTC.
def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return dt


## @brief Incorpora un lote de respuestas y reconstruye su memoria de forma atómica.
# @details Comprueba UUID y contenido, inserta los logs aceptados y reconstruye cada pregunta afectada.
# Confirma logs y estados en una misma transacción.
# @param session Sesión que reserva y confirma el lote de reseñas.
# @param items Reseñas ya validadas con id, question_id, correct, elapsed_ms y reviewed_at.
# @param scheduler Planificador FSRS que calcula las transiciones de memoria.
# @param settings Umbrales FSRS usados al guardar el rating de cada respuesta.
# @return Lista ordenada de ReviewOutcome; el commit incluye todos los logs aceptados y sus estados.
# @exception ReplayVersionError si falta un evaluador histórico; el llamador debe revertir el lote.
# @exception sqlalchemy.exc.OperationalError ante bloqueo o fallo de almacenamiento; el llamador hace
# rollback.
# @note Unknown/conflict son rechazos por entrada; no impiden confirmar las demás aceptadas. Una reseña
# suspendida no reactiva la pregunta.
def apply_reviews(
    session: Session, items: list[dict], scheduler: Scheduler, settings: Settings
) -> list[ReviewOutcome]:
    # Reservamos la escritura antes de comprobar UUID y estados del lote.
    session.execute(text("BEGIN IMMEDIATE"))
    outcomes: list[ReviewOutcome] = []
    affected = set()
    seen = {}
    # Guardamos en seen el contenido de cada UUID para detectar contradicciones dentro del lote.
    for item in items:
        review_id = str(UUID(str(item["id"])))
        question_id = str(item["question_id"])
        reviewed_at = _to_naive_utc(item["reviewed_at"])
        existing = session.get(ReviewLog, review_id)
        # Comparamos el contenido con el log existente antes de confirmar un duplicado.
        if existing is not None:
            identical = (existing.question_id == question_id and existing.correct == item["correct"]
                         and existing.elapsed_ms == item["elapsed_ms"] and existing.reviewed_at == reviewed_at)
            outcomes.append(ReviewOutcome(review_id, "duplicate" if identical else "conflict",
                                          acknowledged=identical,
                                          reason=None if identical else "uuid_payload_mismatch"))
            continue
        payload = (question_id, item["correct"], item["elapsed_ms"], reviewed_at)
        if review_id in seen and seen[review_id] != payload:
            outcomes.append(ReviewOutcome(review_id, "conflict", acknowledged=False,
                                          reason="uuid_payload_mismatch"))
            continue
        seen[review_id] = payload
        state_row = session.get(QuestionState, question_id)
        if state_row is None:
            outcomes.append(ReviewOutcome(review_id, "unknown_question"))
            continue

        if question_id not in affected:
            # Conservamos la base heredada antes de añadir el primer repaso de esta pregunta.
            base = ensure_legacy_base(session, state_row, scheduler)
        else:
            from ..models import ReviewReplayBase
            base = session.get(ReviewReplayBase, question_id)
        if base is not None and reviewed_at <= base.through_at:
            outcomes.append(ReviewOutcome(review_id, "conflict", acknowledged=False,
                                          reason="legacy_before_checkpoint"))
            continue

        rating = map_rating(bool(item["correct"]), int(item["elapsed_ms"]), settings)
        session.add(ReviewLog(
            id=review_id,
            question_id=question_id,
            rating=rating,
            correct=bool(item["correct"]),
            elapsed_ms=int(item["elapsed_ms"]),
            reviewed_at=reviewed_at,
            received_at=utcnow(),
            scheduler_version=getattr(scheduler, "version", "bitacora-fsrs-5-v1"),
        ))
        # Hacemos visible este UUID a la siguiente entrada, con autoflush desactivado.
        session.flush()
        affected.add(question_id)
        outcomes.append(ReviewOutcome(review_id, "applied"))
    for question_id in sorted(affected):
        # Reconstruimos una vez cada pregunta afectada con todos sus logs ya insertados.
        state_row = session.get(QuestionState, question_id)
        for key, value in vars(replay_question(session, question_id, scheduler)).items():
            setattr(state_row, key, value)
    session.commit()
    return outcomes


## @brief Cuenta días consecutivos que alcanzan la meta de respuestas.
# @details Cuenta logs por día en USER_TIMEZONE. Si hoy no alcanza la meta, empieza desde ayer y se detiene en
# el primer día incompleto.
# @param session Sesión para consultar las fechas reviewed_at del historial.
# @param settings Zona horaria y meta diaria de reseñas.
# @param goal Meta opcional de logs por día; None usa daily_review_goal y 1 mide días activos.
# @param now Instante de referencia; si es None, se utiliza la hora actual.
# @return Número entero de días consecutivos que satisfacen la meta.
def current_streak(session: Session, settings: Settings, *, goal=None, now=None) -> int:
    """Días que cumplen la meta; hoy incompleto mantiene la racha de ayer."""
    tz = ZoneInfo(settings.user_timezone)
    rows = session.execute(select(ReviewLog.reviewed_at)).scalars().all()
    counts = Counter(
        # Convertimos reviewed_at al día local para contar también las respuestas subidas tarde.
        dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).date() for dt in rows
    )
    threshold = settings.daily_review_goal if goal is None else goal
    # Seleccionamos los días que alcanzan threshold antes de recorrer la racha.
    local_dates = {day for day, count in counts.items() if count >= threshold}
    if not local_dates:
        return 0
    today = (now.astimezone(tz) if now else datetime.now(tz)).date()
    day = today if today in local_dates else today - timedelta(days=1)
    if day not in local_dates:
        return 0
    streak = 0
    while day in local_dates:
        streak += 1
        day -= timedelta(days=1)
    return streak
