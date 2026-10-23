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
# @details Todo fallo produce again. Un acierto por debajo de fsrs_fast_ms es easy; por encima de fsrs_slow_ms
# es hard; los límites incluidos y el intervalo interior son good.
# @param correct Indica si la respuesta coincide con la solución, antes de mapearla a una valoración FSRS.
# @param elapsed_ms Milisegundos empleados en responder una pregunta; no representan duración de sesión.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Cadena again, hard, good o easy.
def map_rating(correct: bool, elapsed_ms: int, settings: Settings) -> str:
    # El fallo siempre es again; los umbrales de milisegundos separan hard/good/easy únicamente en aciertos.
    if not correct:
        return "again"
    if elapsed_ms > settings.fsrs_slow_ms:
        return "hard"
    if elapsed_ms < settings.fsrs_fast_ms:
        return "easy"
    return "good"


## @brief Resultado individual que permite gestionar la outbox del cliente.
# @details Distingue aplicación, reenvío idéntico, pregunta desconocida y conflicto sin exigir que el móvil
# interprete el estado interno de SQLite.
@dataclass
class ReviewOutcome:
    # acknowledged permite retirar la entrada de la outbox; retryable y reason distinguen reintentos y conflictos.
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
# @details Si dt incluye zona la convierte a UTC y retira tzinfo; si ya es naive lo conserva. La validación
# HTTP exige zona antes de llamar al servicio.
# @param dt Instante original de una respuesta, normalmente ya validado como fecha con zona.
# @return datetime sin tzinfo que representa UTC.
def _to_naive_utc(dt: datetime) -> datetime:
    # La entrada HTTP exige zona, pero SQLite conserva por compatibilidad instantes UTC sin información tzinfo.
    if dt.tzinfo is not None:
        return dt.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return dt


## @brief Incorpora un lote de respuestas y reconstruye su memoria de forma atómica.
# @details BEGIN IMMEDIATE serializa UUID y estado. outcomes mantiene el orden de entrada; seen detecta
# contenido contradictorio incluso en rechazos del lote y affected difiere el replay a una vez por pregunta.
# El flush hace visibles UUID repetidos con autoflush desactivado.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param items Reseñas ya validadas con id, question_id, correct, elapsed_ms y reviewed_at.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Lista ordenada de ReviewOutcome; el commit incluye todos los logs aceptados y sus estados.
# @exception ReplayVersionError si falta un evaluador histórico; el llamador debe revertir el lote.
# @exception sqlalchemy.exc.OperationalError ante bloqueo o fallo de almacenamiento; el llamador hace
# rollback.
# @note Unknown/conflict son rechazos por entrada; no impiden confirmar las demás aceptadas. Una reseña
# suspendida no reactiva la pregunta.
def apply_reviews(
    session: Session, items: list[dict], scheduler: Scheduler, settings: Settings
) -> list[ReviewOutcome]:
    # El bloqueo de escritor cubre consulta de UUID, inserción y replay: dos envíos no pueden aplicar el mismo log.
    # outcomes conserva el orden del lote; affected evita recalcular cada pregunta más de una vez al final.
    session.execute(text("BEGIN IMMEDIATE"))
    outcomes: list[ReviewOutcome] = []
    affected = set()
    seen = {}
    # seen recuerda contenido incluso de entradas rechazadas dentro del lote; el log persistido tiene precedencia.
    for item in items:
        review_id = str(UUID(str(item["id"])))
        question_id = str(item["question_id"])
        reviewed_at = _to_naive_utc(item["reviewed_at"])
        existing = session.get(ReviewLog, review_id)
        # Solo es duplicado si UUID y contenido coinciden; normalizar UTC evita conflictos por distinto offset textual.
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
            # El primer repaso del lote fija, si hace falta, la base heredada antes de insertar nueva historia.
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
        # El flush hace visible este UUID incluso con autoflush=False.
        session.flush()
        affected.add(question_id)
        outcomes.append(ReviewOutcome(review_id, "applied"))
    for question_id in sorted(affected):
        # Reconstruir después de insertar todos los logs hace converger entregas inversas, parciales o cronológicas.
        state_row = session.get(QuestionState, question_id)
        for key, value in vars(replay_question(session, question_id, scheduler)).items():
            setattr(state_row, key, value)
    session.commit()
    return outcomes


## @brief Cuenta días consecutivos que alcanzan la meta de respuestas.
# @details Convierte reviewed_at a USER_TIMEZONE y cuenta logs por día, incluidos envíos atrasados. Hoy
# incompleto empieza a contar desde ayer; un día intermedio sin meta corta la racha.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param goal Meta opcional de logs por día; None usa daily_review_goal y 1 mide días activos.
# @param now Instante de referencia para el cálculo; None usa la hora actual cuando la función lo admite.
# @return Número entero de días consecutivos que satisfacen la meta.
def current_streak(session: Session, settings: Settings, *, goal=None, now=None) -> int:
    """Días que cumplen la meta; hoy incompleto mantiene la racha de ayer."""
    tz = ZoneInfo(settings.user_timezone)
    rows = session.execute(select(ReviewLog.reviewed_at)).scalars().all()
    counts = Counter(
        # Los días dependen de reviewed_at original y de la zona local, no de cuándo se subió la respuesta offline.
        dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).date() for dt in rows
    )
    threshold = settings.daily_review_goal if goal is None else goal
    # threshold permite distinguir racha por meta y días activos; hoy incompleto conserva la racha acabada ayer.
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
