## @file mobile_dto.py
# @brief Define los DTO públicos del protocolo Core–Mobile v1.
# @details Pydantic valida tipos y Literal; la configuración y los servicios comprueban
# rangos y relaciones entre campos. Los instantes publicados son UTC; las fechas de
# calendario corresponden al día local del usuario.
"""DTO públicos del protocolo Core–Mobile v1."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


## @brief Reúne el contenido para presentar y corregir una pregunta sin conexión.
# @details El servicio comprueba la validez del material antes de publicarlo en QuestionDTO.
class MCQPayload(BaseModel):
    ## @brief Contiene el enunciado de la pregunta.
    statement: str
    ## @brief Contiene el texto de la respuesta correcta para la corrección local.
    answer: str
    ## @brief Reúne las respuestas incorrectas disponibles para esta pregunta.
    # @details PlanningParameters.distractors_shown fija cuántas se muestran;
    # el servicio comprueba que haya suficientes alternativas distintas.
    distractors: list[str]
    ## @brief Explica la solución de statement y answer sin consultar al Core.
    explanation: str
    payload_version: int = 1


## @brief Publica el estado canónico FSRS de una pregunta replicada al móvil.
# @note Solo incluye respuestas incorporadas al Core; las pendientes del móvil quedan fuera.
class StateDTO(BaseModel):
    ## @brief Expresa la estabilidad de memoria en días, finita y no negativa.
    # @details FSRS la usa para estimar el recuerdo; puede ser cero antes del primer repaso.
    stability: float
    ## @brief Expresa la dificultad FSRS sin unidades, finita y entre 0 y 10.
    # @details El estado inicial admite cero; el planificador calcula valores de 1 a 10 tras responder.
    difficulty: float
    ## @brief Indica el vencimiento UTC, o None si aún no está definido.
    # @details Una pregunta conocida solo es candidata si due no supera el instante del plan.
    due: datetime | None
    ## @brief Indica la fase: new, learning, review o relearning.
    # @details Una pregunta nueva requiere state="new", reps=0 y last_review=None.
    state: Literal["new", "learning", "review", "relearning"]
    ## @brief Cuenta las respuestas canónicas acumuladas, incluidos los fallos.
    # @details Es no negativo y se conserva entre días.
    reps: int
    ## @brief Cuenta los fallos canónicos acumulados, con 0 <= lapses <= reps.
    lapses: int
    ## @brief Indica el último repaso canónico en UTC, o None antes de responder.
    # @details Sirve de referencia para calcular los días transcurridos y la recuperabilidad.
    last_review: datetime | None
    ## @brief Indica el instante UTC del primer acierto, o None si nunca se acertó (G7, selección v3).
    # @details Es monótono: no se revierte aunque después se falle. Desbloquea a las preguntas que dependen de esta.
    unlocked_at: datetime | None = None
    ## @brief Indica si la última respuesta canónica fue correcta, o None si no hay respuestas (G7).
    # @details Con `last_review` permite propagar un fallo al padre inmediato (selección v3).
    last_correct: bool | None = None


## @brief Publica los datos de una asignatura para reemplazar su réplica móvil.
class CourseDTO(BaseModel):
    ## @brief Identifica la asignatura referenciada por QuestionDTO.course_id.
    # @details SyncRecord.id transmite este entero como texto.
    id: int
    ## @brief Identifica la asignatura por su slug en filtros y rutas.
    slug: str
    ## @brief Contiene el nombre visible de la asignatura.
    name: str
    ## @brief Describe la asignatura.
    description: str
    ## @brief Referencia GroupDTO.id como único grupo de reparto de la asignatura.
    # @details El grupo determina su peso y habilitación para el plan automático.
    review_group_id: int
    ## @brief Reúne las etiquetas de la asignatura, independientes de review_group_id.
    tags: list[str]
    ## @brief Conserva el instante UTC de creación de la asignatura en el Core.
    created_at: datetime
    ## @brief Indica la última actualización de la asignatura en UTC.
    # @note El cliente ordena los reemplazos mediante SyncRecord.revision.
    updated_at: datetime


## @brief Publica un grupo de asignaturas y sus reglas de reparto diario.
class GroupDTO(BaseModel):
    ## @brief Identifica el grupo referenciado por CourseDTO.review_group_id.
    # @details Desempata en orden ascendente los grupos con igual tiempo virtual de selección.
    id: int
    ## @brief Contiene el nombre visible del grupo de repaso.
    name: str
    ## @brief Fija el peso relativo del grupo, positivo y sin unidades.
    # @details El reparto compara eventos k/weight entre grupos con candidatas;
    # duplicar el peso aumenta su frecuencia relativa sin reservar una cuota fija.
    # @note Los coeficientes FSRS se publican por separado en PlanningParameters.weights.
    weight: float
    ## @brief Habilita las asignaturas del grupo para la selección automática.
    # @details Con False el grupo sigue replicándose y admite selección manual explícita.
    enabled: bool
    ## @brief Conserva el instante UTC de creación del grupo en el Core.
    created_at: datetime
    ## @brief Indica la última actualización del grupo en UTC.
    # @note El cliente ordena los reemplazos mediante SyncRecord.revision.
    updated_at: datetime


## @brief Reúne una pregunta activa de elección múltiple y su estado de memoria.
# @details El servicio valida payload y state y los publica en un mismo reemplazo.
# @note El plan diario comprueba además el vencimiento y los cupos disponibles.
class QuestionDTO(BaseModel):
    ## @brief Identifica la pregunta en el Core y el móvil.
    # @details Coincide con SyncRecord.id para entity="question" y es el último desempate del plan.
    id: str
    ## @brief Referencia CourseDTO.id para obtener la asignatura y su review_group_id.
    course_id: int
    ## @brief Fija mcq como único tipo de pregunta replicable en v1.
    type: Literal["mcq"]
    ## @brief Contiene el material MCQ completo para presentar y corregir sin conexión.
    payload: MCQPayload
    ## @brief Fija active como estado de publicación de la pregunta.
    # @details La retirada o invalidez del material se comunica mediante una baja SyncRecord.
    status: Literal["active"]
    ## @brief Aporta el estado FSRS canónico para seleccionar candidatas.
    state: StateDTO
    ## @brief Lista las preguntas activas de las que depende esta (prerrequisitos efectivos, ya aplanados) (G7).
    # @details Una nueva queda bloqueada mientras alguna no tenga `state.unlocked_at`. Un id que no esté en la réplica se trata
    # como desbloqueado. La app no conoce el grafo: solo estos ids.
    prerequisite_question_ids: list[str] = []
    ## @brief Etiqueta «estate atento»: `inferred` o `external` (padre sin cita textual) o `conflict` (nodo en contradicción).
    attention: Literal["inferred", "external", "conflict"] | None = None


## @brief Publica una versión completa de una entidad o su baja de la réplica.
# @details El cliente usa (entity, id) como clave y conserva la mayor revision,
# incluidas las bajas, para ignorar registros antiguos o repetidos.
# @note El productor mantiene la coherencia entre entity, deleted y data.
class SyncRecord(BaseModel):
    ## @brief Indica el tipo de entidad: course, review_group o question.
    # @details Determina el espacio de identificadores de id y el DTO esperado en data.
    entity: Literal["course", "review_group", "question"]
    ## @brief Identifica la entidad como texto dentro del espacio entity.
    # @details Los IDs enteros de asignaturas y grupos se convierten a texto.
    id: str
    ## @brief Ordena versiones y bajas mediante la secuencia global del Core.
    # @details Las revisiones de una entidad pueden no ser consecutivas.
    revision: int
    ## @brief Marca la retirada del contenido local conservando su revisión.
    # @details True exige data=None y también representa preguntas que dejan de ser publicables.
    deleted: bool
    ## @brief Contiene el reemplazo completo de la entidad, o None para una baja.
    # @details entity determina si contiene CourseDTO, GroupDTO o QuestionDTO; None se serializa como null.
    data: CourseDTO | GroupDTO | QuestionDTO | None


## @brief Publica la configuración necesaria para interpretar el plan en el móvil.
# @details Los máximos diarios se combinan con el consumo de DailyUsageDTO.
class PlanningParameters(BaseModel):
    ## @brief Identifica la versión del planificador FSRS activo en el Core.
    # @details Permite interpretar weights y StateDTO.
    scheduler_version: str
    ## @brief Reúne los coeficientes FSRS en el orden de scheduler_version.
    # @details FSRS-5 utiliza 19 valores, distintos del peso de reparto GroupDTO.weight.
    weights: list[float]
    ## @brief Expresa la probabilidad objetivo de recuerdo como fracción de 0 a 1.
    # @details El productor v1 comunica 0.9, equivalente al 90 %.
    desired_retention: float
    ## @brief Indica la zona IANA que delimita el día de consumo del usuario.
    # @details Relaciona local_date con los instantes UTC, incluidos los cambios de horario de verano.
    user_timezone: str
    ## @brief Limita las preguntas cuya primera respuesta histórica cae en el día local.
    # @details Settings admite de 0 a 10000; cero impide estrenar preguntas.
    # Cada primera respuesta consume además daily_question_budget.
    new_questions_per_day: int
    ## @brief Limita las respuestas planificables de preguntas nuevas y conocidas por día local.
    # @details Settings admite de 1 a 10000; cada respuesta a una misma pregunta consume una unidad.
    daily_question_budget: int
    ## @brief Fija la meta diaria de respuestas para medir el progreso.
    # @details Settings admite de 1 a 10000; esta meta es independiente de daily_question_budget.
    daily_review_goal: int
    ## @brief Fija cuántas respuestas incorrectas se muestran en cada repaso.
    # @details Settings exige al menos una y no superar la reserva configurada;
    # el contenido debe aportar suficientes distractores válidos.
    distractors_shown: int
    ## @brief Identifica las reglas deterministas de selección de candidatas.
    # @details v1 anuncia weighted-finish-v4 (o v1/v2/v3 si se configura): reparto por eventos racionales, prioridad de repasos y
    # desempates; v3 añade el bloqueo por prerrequisitos y la propagación del fallo al padre inmediato; v4 añade el
    # enfriamiento de 24 h (lo repasado hace menos solo rellena al final de la cola).
    selection_version: str
    ## @brief Desactiva la reprogramación FSRS persistente sin conexión.
    # @details Solo admite False; el cliente registra respuestas pendientes y recibe el estado canónico del Core.
    offline_rescheduling: bool


## @brief Publica el consumo canónico y los cupos restantes del día local.
# @details Los contadores abarcan desde la medianoche local incluida hasta la siguiente excluida,
# convertidas a UTC con PlanningParameters.user_timezone.
# @note Excluye las respuestas pendientes del móvil; descargar candidatas no consume cupo.
class DailyUsageDTO(BaseModel):
    ## @brief Indica la fecha de los contadores en user_timezone, sin hora ni zona propias.
    # @details Puede diferir de la fecha UTC de SyncPage.generated_at cerca de medianoche.
    local_date: date
    ## @brief Cuenta las respuestas canónicas del día, incluidas primeras respuestas y repeticiones.
    # @details Puede superar el presupuesto configurado si ya se registró más consumo.
    reviews_today: int
    ## @brief Cuenta las preguntas cuya primera respuesta histórica cae en el día local.
    # @details Usa el mínimo reviewed_at de cada pregunta; cada una aporta como máximo una unidad.
    new_answered_today: int
    ## @brief Indica las respuestas restantes para preguntas nuevas y conocidas.
    # @details Es max(0, daily_question_budget - reviews_today).
    daily_budget_remaining: int
    ## @brief Indica las primeras respuestas disponibles para el día local.
    # @details Es max(0, new_questions_per_day - new_answered_today);
    # seleccionar una nueva requiere también una unidad de daily_budget_remaining.
    new_budget_remaining: int


## @brief Agrupa registros y metadatos de una página de sincronización móvil.
# @details El bootstrap conserva un corte entre páginas y omite bajas; la lectura de cambios
# entrega todas las revisiones y bajas del intervalo. Los cursores son opacos, firmados y
# ligados al contexto de sincronización y a la configuración.
# @note El productor coordina has_more y changes_cursor; el modelo no impone esa relación.
class SyncPage(BaseModel):
    ## @brief Fija la versión del protocolo de transporte en 1.
    # @details Es independiente de las versiones FSRS y de selección de parameters.
    protocol_version: Literal[1] = 1
    ## @brief Reúne los registros de esta página en orden de revisión.
    # @details La lista puede estar vacía; el avance se consulta mediante los cursores.
    records: list[SyncRecord]
    ## @brief Permite continuar la misma lectura después de esta página.
    # @details El cliente reutiliza la cadena íntegra; puede avanzar aunque records esté vacío.
    next_cursor: str
    ## @brief Indica si quedan filas por paginar hasta el corte actual.
    # @details True exige continuar con next_cursor; False permite pasar al flujo de cambios.
    has_more: bool
    ## @brief Permite leer cambios posteriores al corte, o vale None mientras quedan páginas.
    # @details El productor lo entrega cuando has_more=False, también al completar un bootstrap.
    changes_cursor: str | None = None
    ## @brief Reúne la configuración de planificación publicada con esta página.
    # @details El servicio la incluye en el contexto que comprueba al validar los cursores.
    parameters: PlanningParameters
    ## @brief Informa del consumo canónico observado al generar la página.
    # @details Se interpreta con parameters y generated_at.
    daily_usage: DailyUsageDTO
    ## @brief Indica el instante UTC con zona en que se generan los metadatos.
    # @details Sirve de referencia para daily_usage; el corte del bootstrap queda en el cursor.
    generated_at: datetime
