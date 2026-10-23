## @file stats.py
# @brief Contrato HTTP de estadísticas globales, por asignatura y por grupo.

"""Estadísticas sobre datos confirmados del Core."""

from datetime import date, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_session, get_settings
from ..mobile_dto import DailyUsageDTO
from ..security import require_role
from ..services.stats import overview

## @brief Router de estadísticas permitido a review y admin; solo consulta datos confirmados.
router = APIRouter(tags=["stats"], dependencies=[Depends(require_role("review"))])


## @brief Mide cobertura del material vigente, no del historial retirado.
# @details Un chunk está cubierto si tiene al menos una MCQ activa válida con estado válido; el porcentaje
# global se calcula con totales de chunks.
class CoverageCounts(BaseModel):
    # ratio es covered_chunks/total_chunks, o cero en catálogo vacío; no una media de porcentajes por asignatura.
    ## @brief Cantidad de fragmentos vigentes de documentos presentes.
    total_chunks: int
    ## @brief Fragmentos del total con al menos una pregunta repasable válida.
    covered_chunks: int
    ## @brief Diferencia entre total_chunks y covered_chunks.
    uncovered_chunks: int
    ## @brief covered_chunks dividido por total_chunks; cero si el denominador es cero.
    ratio: float


## @brief Bloque de métricas del catálogo y del repaso confirmado.
# @details Los status editoriales cuentan filas, mientras reviewable/new/due exigen validez de payload y
# estado. El backlog no desaparece al deshabilitar un grupo ni al aplicar cuotas diarias.
class Counts(BaseModel):
    # active/suspended/stale cuentan filas por status; reviewable/new/due exigen MCQ y estado de repaso válidos.
    # reviews_today cuenta logs, questions_reviewed_today preguntas distintas y states desglosa las repasables.
    ## @brief Filas de preguntas con status active, aunque su payload antiguo sea inválido.
    active: int
    ## @brief Filas de preguntas suspendidas y excluidas de selección.
    suspended: int
    ## @brief Filas cuyo status editorial es stale.
    stale: int
    ## @brief MCQ activas con payload y QuestionState válidos según los filtros actuales.
    reviewable: int
    ## @brief Repasables con fase new, reps=0 y last_review ausente.
    new: int
    ## @brief Repasables ya programadas con due no nulo y vencido, antes de aplicar cupos.
    due: int
    ## @brief Número de logs aceptados en el día local, incluidos varios de la misma pregunta.
    reviews_today: int
    ## @brief Preguntas distintas con al menos un log en el día local.
    questions_reviewed_today: int
    ## @brief Conteo de repasables por fase new, learning, review y relearning.
    states: dict[str, int]
    ## @brief Totales y ratio de los chunks vigentes cubiertos por preguntas repasables.
    coverage: CoverageCounts


## @brief Añade identidad de asignatura al bloque de métricas.
# @details Su group_id refleja pertenencia actual; las reseñas se atribuyen a esa pertenencia porque los logs
# no almacenan grupos históricos.
class CourseCounts(Counts):
    ## @brief ID persistido de la asignatura del desglose.
    id: int
    ## @brief Identificador legible e inmutable de esa asignatura.
    slug: str
    ## @brief Grupo al que pertenece actualmente el curso, usado para agregar estas métricas.
    group_id: int


## @brief Añade identidad y habilitación al agregado de cursos de un grupo.
# @details Deshabilitar selección automática no oculta el grupo ni elimina su backlog, cobertura o actividad
# confirmada.
class GroupCounts(Counts):
    ## @brief ID estable del grupo agregado.
    id: int
    ## @brief Nombre visible del grupo de repaso.
    name: str
    ## @brief Participación en selección automática; no filtra su presencia en estadísticas.
    enabled: bool


## @brief Agrupa métricas globales, de cursos y de grupos con consumo diario.
# @details Todos los datos comparten calculated_at/local_date/timezone. El alias global publica un nombre JSON
# válido aunque sea palabra reservada en Python.
class OverviewResponse(BaseModel):
    # global es el nombre JSON público; global_counts evita usar una palabra reservada como atributo Python.
    # calculated_at/local_date/timezone fijan la referencia temporal común de cursos, grupos y consumo diario.
    ## @brief Instante UTC de referencia para todos los contadores de la respuesta.
    calculated_at: datetime
    ## @brief Día del usuario que delimita los contadores diarios.
    local_date: date
    ## @brief Zona IANA usada para definir local_date y sus límites UTC.
    timezone: str
    ## @brief Métricas totales publicadas como clave JSON global mediante alias.
    global_counts: Counts = Field(alias="global")
    ## @brief Métricas e identidad de cada asignatura actual.
    courses: list[CourseCounts]
    ## @brief Métricas agregadas por el grupo actual de cada asignatura.
    groups: list[GroupCounts]
    ## @brief Consumo confirmado y presupuesto restante del día, compartido con planificación y réplica.
    daily_usage: DailyUsageDTO


## @brief Devuelve las métricas canónicas desde un único snapshot de lectura.
# @details BEGIN explícito mantiene consistencia entre catálogo, cobertura y logs aunque otros dispositivos
# envíen respuestas concurrentemente. El servicio conserva el desglose por grupo actual.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return OverviewResponse con métricas, consumo y referencia temporal común.
@router.get("/stats/overview", response_model=OverviewResponse)
def get_overview(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    # El snapshot mantiene todos los contadores en el mismo estado confirmado aunque lleguen reseñas concurrentes.
    session.execute(text("BEGIN"))
    return overview(session, settings)
