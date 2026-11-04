## @file reviews.py
# @brief Recepción de respuestas offline y consulta de rachas con metas por día local.

"""Reseñas por lotes (rol review) y racha (decisiones 21, 22, 23)."""

from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StrictBool, StrictInt, field_validator
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.reviews import apply_reviews
from ..services.stats import streak_summary
from ..services.replay import ReplayVersionError

## @brief Router de reseñas y racha; cada ruta exige review y admite admin mediante require_role.
router = APIRouter(tags=["reviews"])


## @brief Respuesta inmutable de la outbox con identidad generada por el cliente.
# @details Conserva UUID, contenido y fecha original para repetir un envío offline sin aplicarlo dos veces.
class ReviewItem(BaseModel):
    ## @brief UUID generado una sola vez por el cliente y reutilizado con idéntico contenido en cada reenvío.
    id: UUID  # UUID generado por el cliente
    ## @brief UUID estable de la pregunta contestada, incluso si después quedó suspendida.
    question_id: UUID
    ## @brief Booleano estricto que expresa acierto; no admite enteros ni strings como sustitutos.
    correct: StrictBool
    ## @brief Entero estricto entre 0 y 86 400 000 milisegundos; duración de esta respuesta, no de la sesión.
    elapsed_ms: StrictInt = Field(ge=0, le=86_400_000)
    ## @brief Instante ISO con zona entre 2000-01-01 y ahora más cinco minutos; se normaliza a UTC.
    reviewed_at: AwareDatetime

    ## @brief Exige una representación de fecha explícita antes de normalizarla.
    # @details Convierte texto ISO a datetime; AwareDatetime comprueba después la zona horaria.
    # @param cls Clase del modelo que ejecuta la validación, sin modificar su definición.
    # @param value Valor JSON original de reviewed_at, normalmente un string ISO con offset o Z.
    # @return datetime que continuará la validación de zona e intervalo.
    # @exception ValueError si el valor no es una fecha ISO o datetime admitido.
    @field_validator("reviewed_at", mode="before")
    @classmethod
    def explicit_datetime(cls, value):
        if isinstance(value, str):
            # Convertimos el texto ISO antes de comprobar que incluye zona horaria.
            try:
                return datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("reviewed_at requiere fecha ISO 8601 con zona") from exc
        if not isinstance(value, datetime):
            raise ValueError("reviewed_at requiere fecha ISO 8601 con zona")
        return value

    ## @brief Normaliza el repaso a UTC y rechaza relojes fuera del intervalo admitido.
    # @details Admite fechas desde 2000-01-01 hasta ahora más cinco minutos y las normaliza a UTC.
    # @param cls Clase del modelo que ejecuta la validación, sin modificar su definición.
    # @param value Fecha con zona ya validada por AwareDatetime.
    # @return datetime consciente de zona normalizado a UTC.
    # @exception ValueError si la fecha es anterior al año 2000 o supera ahora más cinco minutos.
    @field_validator("reviewed_at")
    @classmethod
    def valid_instant(cls, value):
        # Convertimos la fecha a UTC y comprobamos el margen de cinco minutos futuros.
        value = value.astimezone(timezone.utc)
        if value < datetime(2000, 1, 1, tzinfo=timezone.utc) or value > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise ValueError("reviewed_at fuera del intervalo admitido (2000–ahora + 5 minutos)")
        return value


## @brief Lote acotado de respuestas que se valida antes de escribir.
# @details Exige entre 1 y 500 respuestas válidas antes de iniciar la escritura.
class ReviewBatch(BaseModel):
    ## @brief Lista de 1–500 ReviewItem que el servicio incorpora en una única transacción de escritura.
    reviews: list[ReviewItem] = Field(min_length=1, max_length=500)


## @brief Contrato público del resultado de una entrada de la outbox.
# @details Indica si el cliente puede retirar la respuesta o debe conservar un conflicto.
class ReviewOutcomeDTO(BaseModel):
    ## @brief UUID de la entrada a la que corresponde el resultado.
    review_id: str
    ## @brief applied, duplicate, unknown_question o conflict, según el efecto semántico confirmado.
    status: Literal["applied", "duplicate", "unknown_question", "conflict"]
    ## @brief True permite retirar o archivar esta entrada; False exige conservar el conflicto.
    acknowledged: bool
    ## @brief Indica si la entrada admite reintento automático; los rechazos semánticos actuales son
    # permanentes.
    retryable: bool
    ## @brief Código explicativo opcional, como uuid_payload_mismatch o legacy_before_checkpoint.
    reason: str | None


## @brief Sobre de los resultados de un lote confirmado.
# @details Mantiene los resultados en el orden de las entradas del lote.
class ReviewResponse(BaseModel):
    ## @brief Resultados individuales en el mismo orden que las respuestas del lote.
    outcomes: list[ReviewOutcomeDTO]


## @brief Resume el cierre diario por número de reseñas y actividad mínima.
# @details Separa los días que alcanzan goal de los días con alguna respuesta.
class StreakResponse(BaseModel):
    ## @brief Días consecutivos que alcanzan goal; hoy incompleto mantiene el tramo terminado ayer.
    streak: int
    ## @brief Días consecutivos con al menos una reseña, independiente de completar la meta.
    active_days_streak: int
    ## @brief Zona IANA que delimita días de estudio y sus cambios de horario.
    timezone: str
    ## @brief Número configurable de reseñas aceptadas necesario para completar un día.
    goal: int
    ## @brief Logs cuyo reviewed_at cae en la fecha local actual.
    today_reviews: int
    ## @brief True si today_reviews alcanza o supera goal.
    goal_met_today: bool
    ## @brief Fecha local a la que corresponden today_reviews y goal_met_today.
    local_date: date
    ## @brief Instante de referencia del cálculo, expresado con zona UTC.
    calculated_at: datetime


## @brief Incorpora un lote validado y expone resultados individuales para la outbox.
# @details Incorpora el lote y devuelve un resultado por entrada. Revierte toda la transacción si falla el
# almacenamiento o falta una versión del planificador.
# @param body Lote de respuestas ya validadas.
# @param session Sesión donde se incorporan los logs y se reconstruyen sus estados.
# @param scheduler Planificador FSRS que calcula las transiciones de memoria.
# @param settings Umbrales FSRS utilizados al valorar cada respuesta.
# @return ReviewResponse con outcomes en el mismo orden que el lote recibido.
# @exception HTTPException 503 con retryable=true si el almacenamiento no permite confirmar.
# @exception HTTPException 409 si el replay exige una versión de Scheduler no disponible.
# @note Los conflictos por entrada vuelven como outcomes; no se confunden con una transacción completa
# fallida.
@router.post("/reviews", response_model=ReviewResponse, dependencies=[Depends(require_role("review"))],
             responses={409: {"description": "Versión histórica del planificador no disponible; lote no confirmado"},
                        503: {"description": "Lote no confirmado; reintentar todos los UUID"}})
def post_reviews(
    body: ReviewBatch,
    session: Session = Depends(get_session),
    scheduler: Scheduler = Depends(get_scheduler),
    settings: Settings = Depends(get_settings),
):
    try:
        outcomes = apply_reviews(
            session, [r.model_dump() for r in body.reviews], scheduler, settings
        )
    except OperationalError as exc:
        session.rollback()
        raise HTTPException(503, {"code": "storage_unavailable", "retryable": True},
                            headers={"Retry-After": "1"}) from exc
    except ReplayVersionError as exc:
        session.rollback()
        raise HTTPException(409, {"code": "scheduler_version_unavailable", "retryable": False}) from exc
    return {"outcomes": [vars(o) for o in outcomes]}


## @brief Consulta la racha por objetivo y el contador separado de días activos.
# @details Fija un snapshot de lectura para contar rachas y consumo del día sobre los mismos datos.
# @param session Sesión que fija el snapshot para consultar reseñas y rachas.
# @param settings Zona horaria y meta diaria de reseñas.
# @return StreakResponse con metas, contadores y referencia temporal.
@router.get("/stats/streak", response_model=StreakResponse, dependencies=[Depends(require_role("review"))])
def get_streak(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    from sqlalchemy import text
    session.execute(text("BEGIN"))
    return streak_summary(session, settings)
