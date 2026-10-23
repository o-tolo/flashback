## @file mobile_dto.py
# @brief Define los objetos públicos de intercambio del protocolo Core–Mobile v1.
# @details Los modelos Pydantic describen contenido, estado canónico de memoria,
# configuración del plan y páginas de sincronización. Las referencias entre entidades
# se conservan mediante identificadores; las fechas publicadas por el servicio se
# normalizan a UTC, salvo las fechas de calendario expresadas en el día local.
# Los tipos y Literal se validan aquí; los rangos numéricos y las relaciones de
# negocio descritos en los campos se garantizan en configuración, dominio o servicio,
# pues estos DTO no declaran restricciones Field ni validadores adicionales.
# @note Construir o serializar estos objetos no persiste cambios ni consume cupos.
"""DTO públicos del protocolo Core–Mobile v1."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


## @brief Transporta el contenido completo de una pregunta de elección múltiple.
# @details Incluye enunciado, solución, reserva de respuestas incorrectas y explicación.
# La solución viaja con el contenido para que el móvil pueda corregir sin conexión;
# la validez del material se comprueba antes de publicarlo en QuestionDTO.
# @note Las cadenas y la lista son obligatorias; el DTO no añade límites de longitud
# ni comprueba por sí solo que las alternativas sean distintas.
class MCQPayload(BaseModel):
    ## @brief Texto del enunciado que se presenta al estudiar la pregunta.
    # @details Se transmite como cadena íntegra, sin unidad ni límite de caracteres
    # declarado en este DTO; corresponde a la solución de answer.
    statement: str
    ## @brief Texto de la respuesta correcta utilizado en la corrección local.
    # @details Es el contenido de la solución, no un índice dentro de distractors;
    # forma parte de las opciones que presenta el cliente.
    answer: str
    ## @brief Reserva de textos de respuestas incorrectas de esta misma pregunta.
    # @details Cada elemento es una alternativa a answer; el número mostrado se
    # comunica en PlanningParameters.distractors_shown y la suficiencia de la reserva
    # se valida en el servicio de preguntas, no mediante restricciones de esta lista.
    distractors: list[str]
    ## @brief Explicación de la solución que puede consultarse sin conexión.
    # @details Cadena asociada a statement y answer, sin límite de longitud declarado
    # aquí; permite dar contexto a la corrección sin pedir más contenido al Core.
    explanation: str


## @brief Publica el estado canónico FSRS de una pregunta replicada al móvil.
# @details Los parámetros de memoria, la fase y los contadores corresponden a una
# misma versión del estado. El servicio admite estabilidad finita no negativa,
# dificultad finita entre 0 y 10 y contadores con 0 <= lapses <= reps; cero permite
# representar preguntas todavía nuevas. Las fechas opcionales son instantes UTC.
# @note El móvil recibe este estado para seleccionar material; las respuestas locales
# pendientes no cambian el estado canónico hasta reconciliarse con el Core.
class StateDTO(BaseModel):
    ## @brief Estabilidad de memoria en días, finita y no negativa en el dominio.
    # @details Es la escala temporal usada por FSRS para estimar el recuerdo;
    # puede valer cero antes del primer repaso y se relaciona con last_review.
    stability: float
    ## @brief Dificultad FSRS sin unidades, admitida por el dominio entre 0 y 10.
    # @details El cero permite representar el estado inicial; el planificador calcula
    # dificultades de 1 a 10 tras responder. No es una probabilidad de recuerdo.
    difficulty: float
    ## @brief Instante UTC de vencimiento, o None si todavía no está definido.
    # @details Las preguntas conocidas necesitan un vencimiento no posterior al
    # instante del plan para ser candidatas; las nuevas pueden carecer de él.
    due: datetime | None
    ## @brief Fase de memoria: new, learning, review o relearning exclusivamente.
    # @details La condición de pregunta nueva combina new, reps igual a cero y
    # last_review ausente; este campo aislado no determina el consumo del cupo.
    state: Literal["new", "learning", "review", "relearning"]
    ## @brief Número acumulado de respuestas incorporadas al estado canónico.
    # @details Contador entero no negativo del dominio, incluidas las respuestas
    # fallidas; se conserva entre días y constituye la cota superior de lapses.
    reps: int
    ## @brief Número acumulado de fallos incorporados al estado de la pregunta.
    # @details Contador entero entre cero y reps en los estados válidos; no mide
    # días de estudio ni todas las respuestas que consumen el presupuesto diario.
    lapses: int
    ## @brief Instante UTC del último repaso canónico, o None antes de responder.
    # @details Referencia temporal para calcular los días transcurridos y la
    # recuperabilidad; no incluye una respuesta que siga pendiente en el móvil.
    last_review: datetime | None


## @brief Describe una asignatura y sus referencias para la réplica móvil.
# @details Cada asignatura pertenece a un solo grupo de reparto mediante
# review_group_id. Sus etiquetas son metadatos independientes de esa pertenencia;
# las preguntas apuntan a la asignatura usando QuestionDTO.course_id.
# @note Las fechas del servicio son UTC y el registro se aplica como reemplazo
# completo de la entidad, no como un parche de campos sueltos.
class CourseDTO(BaseModel):
    ## @brief Identificador entero de la asignatura en el Core.
    # @details Referencia estable de QuestionDTO.course_id; SyncRecord representa
    # este mismo identificador como texto al formar la clave de sincronización.
    id: int
    ## @brief Nombre corto de la asignatura utilizado en filtros y rutas.
    # @details Identifica la asignatura por su slug de dominio, independiente del
    # nombre visible; este DTO no impone formato ni longitud adicionales.
    slug: str
    ## @brief Nombre visible de la asignatura que se presenta al usuario.
    # @details Cadena descriptiva vinculada a id; los filtros del plan usan slug
    # y la pertenencia al grupo, no este texto de presentación.
    name: str
    ## @brief Descripción textual de la asignatura replicada por completo.
    # @details Es metadato de la entidad, sin unidad ni límite de tamaño declarado
    # en el DTO; no participa en los pesos ni en los desempates del plan.
    description: str
    ## @brief Identificador del único grupo de reparto al que pertenece el curso.
    # @details Referencia a GroupDTO.id; determina el peso y la habilitación usados
    # en la planificación automática, con independencia de las etiquetas tags.
    review_group_id: int
    ## @brief Etiquetas textuales asociadas a la asignatura.
    # @details Lista de metadatos independientes de review_group_id; no representa
    # pesos ni varios grupos de revisión. No se declara una cardinalidad máxima.
    tags: list[str]
    ## @brief Instante UTC de creación de la asignatura en el Core.
    # @details Referencia temporal original de la entidad; se conserva al replicar
    # y no indica cuándo descargó el móvil este registro.
    created_at: datetime
    ## @brief Instante UTC de la última actualización de la asignatura publicada.
    # @details Describe la entidad; para decidir entre reemplazos de sincronización
    # se emplea SyncRecord.revision, no la comparación de esta fecha.
    updated_at: datetime


## @brief Expone un grupo de asignaturas y su participación en el reparto diario.
# @details El plan agrupa candidatas por este identificador y mezcla los grupos
# con pesos relativos positivos. Un grupo deshabilitado sigue pudiendo replicarse
# y seleccionarse expresamente en un plan manual.
# @note weight pertenece al reparto entre grupos; los coeficientes FSRS se publican
# por separado en PlanningParameters.weights y tienen otra función.
class GroupDTO(BaseModel):
    ## @brief Identificador entero del grupo al que pueden apuntar las asignaturas.
    # @details Referencia de CourseDTO.review_group_id y criterio ascendente de
    # desempate cuando dos grupos tienen el mismo tiempo virtual de selección.
    id: int
    ## @brief Nombre visible del grupo de revisión.
    # @details Texto de presentación asociado a id, sin unidad ni longitud máxima
    # declarada aquí; no altera la cuota relativa ni los desempates.
    name: str
    ## @brief Peso relativo sin unidades, estrictamente positivo en el dominio.
    # @details Los grupos disponibles compiten mediante eventos k/weight;
    # duplicar el peso aumenta su frecuencia relativa. No es un porcentaje ni
    # reserva una cantidad fija si otros grupos carecen de candidatas.
    weight: float
    ## @brief Indica si el grupo participa en la selección automática.
    # @details False excluye sus asignaturas del plan automático, sin borrar el
    # grupo de la réplica; una selección manual explícita puede incluirlo.
    enabled: bool
    ## @brief Instante UTC de creación del grupo en el Core.
    # @details Fecha propia de la entidad, independiente del día local usado para
    # los cupos y de SyncPage.generated_at.
    created_at: datetime
    ## @brief Instante UTC de la última actualización publicada del grupo.
    # @details Puede reflejar cambios de nombre, peso o habilitación; el orden
    # de aplicación de registros se decide mediante SyncRecord.revision.
    updated_at: datetime


## @brief Reúne una pregunta activa de elección múltiple y su estado de memoria.
# @details El servicio publica únicamente material con contenido y estado válidos
# para la réplica. payload y state viajan en el mismo reemplazo; la asignatura se
# referencia por course_id y aporta indirectamente el grupo de reparto.
# @note Estar activa no implica estar vencida: la selección diaria aplica además
# las condiciones temporales de StateDTO y los cupos disponibles.
class QuestionDTO(BaseModel):
    ## @brief Identificador textual estable de la pregunta en el Core y el móvil.
    # @details Se corresponde con SyncRecord.id cuando entity es question;
    # también interviene como último criterio determinista de desempate del plan.
    id: str
    ## @brief Identificador entero de la asignatura propietaria de la pregunta.
    # @details Referencia a CourseDTO.id; a través de esa asignatura se obtiene
    # review_group_id, sin duplicar la pertenencia al grupo en este DTO.
    course_id: int
    ## @brief Tipo de pregunta replicable, limitado literalmente a mcq.
    # @details Obliga a interpretar payload como MCQPayload; otros tipos de
    # contenido no se publican como QuestionDTO en esta versión del protocolo.
    type: Literal["mcq"]
    ## @brief Contenido completo de elección múltiple, incluida la solución.
    # @details MCQPayload permite presentar y corregir la pregunta sin conexión;
    # su validez respecto a los distractores se comprueba antes de replicarlo.
    payload: MCQPayload
    ## @brief Estado de publicación permitido, limitado literalmente a active.
    # @details El servicio representa la retirada o invalidez del material mediante
    # una baja SyncRecord, en lugar de enviar aquí otros estados de publicación.
    status: Literal["active"]
    ## @brief Estado FSRS canónico correspondiente a esta versión de la pregunta.
    # @details Aporta fase, contadores y vencimiento para seleccionar candidatas;
    # se reemplaza junto al payload al aplicar el registro de sincronización.
    state: StateDTO


## @brief Representa una versión completa de una entidad o su baja de réplica.
# @details La clave del cliente es el par (entity, id). revision procede de la
# secuencia global de cambios y permite ignorar versiones antiguas o repetidas;
# una baja conserva esa versión aunque retire el contenido local.
# @note El productor mantiene la coherencia entre entity, deleted y data; este
# modelo no declara un validador cruzado para imponerla. Conservar la revisión de
# una baja evita que repetir páginas vuelva a introducir contenido retirado.
class SyncRecord(BaseModel):
    ## @brief Clase de entidad: course, review_group o question exclusivamente.
    # @details Selecciona el espacio de identificadores de id y el tipo de DTO
    # esperado en data cuando el registro no representa una baja.
    entity: Literal["course", "review_group", "question"]
    ## @brief Identificador textual de la entidad dentro del espacio entity.
    # @details Los ID enteros de cursos y grupos se convierten a texto; una clave
    # local completa necesita también entity para evitar colisiones entre tipos.
    id: str
    ## @brief Número entero de revisión procedente de la secuencia global del Core.
    # @details Ordena versiones y bajas sin unidad temporal; no tiene por qué ser
    # consecutivo para una entidad. El cliente conserva la mayor revisión aplicada.
    revision: int
    ## @brief Marca una baja que retira el contenido local y conserva su revisión.
    # @details True se publica con data igual a None; también puede representar
    # una pregunta que ya no cumple las condiciones de publicación móvil.
    deleted: bool
    ## @brief Reemplazo completo de la entidad, o None para una baja.
    # @details El productor elige CourseDTO, GroupDTO o QuestionDTO según entity;
    # no se trata de un parche parcial y None se serializa como null.
    data: CourseDTO | GroupDTO | QuestionDTO | None


## @brief Publica la configuración necesaria para interpretar el plan en el móvil.
# @details Versiones, coeficientes y zona horaria permiten reproducir la selección
# e identificar cambios de configuración. Los máximos diarios se combinan con
# DailyUsageDTO; no son reservas consumidas al descargar preguntas.
# @note offline_rescheduling es siempre False: el estado FSRS persistente sigue
# siendo canónico en el Core y se actualiza al incorporar las respuestas.
class PlanningParameters(BaseModel):
    ## @brief Identificador de versión de las reglas del planificador FSRS del Core.
    # @details Permite interpretar weights y StateDTO de forma compatible;
    # procede del planificador activo, no de la versión del protocolo de transporte.
    scheduler_version: str
    ## @brief Coeficientes FSRS ordenados según scheduler_version.
    # @details La implementación FSRS-5 utiliza 19 valores con significado ligado
    # a su posición; no son los pesos relativos entre grupos de GroupDTO.weight.
    # La longitud y los rangos no se restringen mediante este campo de lista.
    weights: list[float]
    ## @brief Probabilidad objetivo de recuerdo, expresada como fracción de 0 a 1.
    # @details El productor v1 comunica 0.9, equivalente al 90 %, como referencia
    # de retención del planificador; el DTO no añade una validación de intervalo.
    desired_retention: float
    ## @brief Nombre IANA de la zona que delimita el día de consumo del usuario.
    # @details Relaciona local_date con los instantes UTC y respeta los cambios
    # de horario de verano; no es un desplazamiento UTC fijo.
    user_timezone: str
    ## @brief Máximo diario de preguntas con primera respuesta histórica ese día local.
    # @details Settings admite de 0 a 10000; cero impide estrenar preguntas.
    # Cada primera respuesta consume además daily_question_budget.
    new_questions_per_day: int
    ## @brief Máximo total de respuestas canónicas permitido por el plan cada día local.
    # @details Settings admite de 1 a 10000; incluye nuevas y conocidas, y varias
    # respuestas a una misma pregunta consumen varias unidades del presupuesto.
    daily_question_budget: int
    ## @brief Meta diaria de respuestas para seguimiento del progreso del usuario.
    # @details Settings admite de 1 a 10000 respuestas; es una meta de actividad
    # independiente del máximo daily_question_budget y no recorta la selección.
    daily_review_goal: int
    ## @brief Número de alternativas incorrectas que se muestran en cada repaso.
    # @details Entero de al menos uno en Settings, sin contar la respuesta correcta;
    # no supera la reserva configurada y exige suficientes distractores válidos.
    distractors_shown: int
    ## @brief Identificador de las reglas deterministas de selección de candidatas.
    # @details El productor v1 anuncia weighted-finish-v1 para el reparto de eventos
    # racionales, prioridad de repasos y desempates que debe interpretar el móvil.
    selection_version: str
    ## @brief Desactiva la reprogramación FSRS persistente sin conexión.
    # @details Literal[False] solo admite False; el cliente puede registrar respuestas
    # pendientes, pero recibe el siguiente estado canónico al sincronizar con el Core.
    offline_rescheduling: Literal[False]


## @brief Informa el consumo canónico y los cupos restantes de un día local.
# @details El día se obtiene con PlanningParameters.user_timezone. reviews_today
# cuenta registros de respuesta del intervalo entre medianoches locales convertido
# a UTC; new_answered_today cuenta preguntas cuyo primer registro histórico cae
# en ese intervalo. Los remanentes se acotan inferiormente a cero.
# @note Es una lectura del Core al generar la página: no incluye la cola pendiente
# del móvil ni descuenta candidatas por el mero hecho de descargarlas.
class DailyUsageDTO(BaseModel):
    ## @brief Fecha de calendario del usuario a la que pertenecen los contadores.
    # @details No contiene hora ni zona; se interpreta con user_timezone y puede
    # diferir de la fecha UTC de SyncPage.generated_at cerca de medianoche.
    local_date: date
    ## @brief Número total de respuestas canónicas registradas durante ese día local.
    # @details Entero no negativo que incluye primeras respuestas y repeticiones
    # de la misma pregunta; puede superar el máximo configurado si ya hubo más uso.
    reviews_today: int
    ## @brief Número de preguntas cuya primera respuesta histórica cae en el día local.
    # @details Cada pregunta aporta a lo sumo una unidad; se calcula con el mínimo
    # reviewed_at histórico por pregunta, no contando todos los estados new actuales.
    new_answered_today: int
    ## @brief Respuestas disponibles antes de más consumo, en unidades de repaso.
    # @details Es max(0, daily_question_budget - reviews_today); incluye la cuota
    # necesaria para nuevas y conocidas y no reserva las preguntas descargadas.
    daily_budget_remaining: int
    ## @brief Primeras respuestas todavía disponibles para el día local.
    # @details Es max(0, new_questions_per_day - new_answered_today); una nueva
    # necesita también una unidad de daily_budget_remaining para seleccionarse.
    new_budget_remaining: int


## @brief Agrupa registros y metadatos de una página de sincronización móvil.
# @details next_cursor continúa la misma clase de lectura; al agotar el intervalo,
# changes_cursor permite iniciar o continuar los cambios posteriores al corte.
# Los cursores son opacos, firmados y ligados al contexto de sincronización y a
# la configuración. El bootstrap fija un corte entre páginas y omite las bajas;
# la lectura de cambios entrega las revisiones y bajas del intervalo en orden.
# @note Una página puede no contener registros visibles y aun así avanzar el cursor.
# generated_at fecha esta lectura; daily_usage no incluye respuestas aún locales
# y el modelo no obliga por sí mismo a coordinar has_more con changes_cursor.
class SyncPage(BaseModel):
    ## @brief Versión del protocolo de transporte, fijada al entero literal 1.
    # @details Tiene valor predeterminado 1 y permite reconocer el esquema público;
    # es independiente de las versiones FSRS y de selección de parameters.
    protocol_version: Literal[1] = 1
    ## @brief Registros completos o bajas incluidos en esta página, en orden de revisión.
    # @details La lista puede estar vacía; el bootstrap omite bajas y el flujo de
    # cambios las conserva. La progresión se consulta en los cursores, no en su tamaño.
    records: list[SyncRecord]
    ## @brief Cursor opaco que continúa la misma lectura después de esta página.
    # @details Siempre es una cadena; conserva el corte del bootstrap cuando procede.
    # Puede avanzar aunque records esté vacío y el cliente debe reutilizarlo íntegro,
    # sin inferir posiciones ni construirlo a partir de revision.
    next_cursor: str
    ## @brief Señala si quedan filas por paginar dentro del intervalo de esta lectura.
    # @details True exige continuar con next_cursor; False indica que se alcanzó
    # el corte actual, aunque puedan aparecer cambios nuevos más adelante.
    has_more: bool
    ## @brief Cursor de cambios posteriores al corte, o None mientras quedan páginas.
    # @details El productor lo entrega cuando has_more es False, incluso al finalizar
    # un bootstrap, para enlazar con el flujo incremental sin perder su frontera.
    # Su valor predeterminado en el modelo es None.
    changes_cursor: str | None = None
    ## @brief Configuración de planificación publicada junto a esta página.
    # @details Reúne versiones, coeficientes, zona y máximos diarios; sus cambios
    # forman parte del contexto que el servicio comprueba al validar los cursores.
    parameters: PlanningParameters
    ## @brief Consumo canónico del día local observado al generar la página.
    # @details Se interpreta con parameters y generated_at; no incorpora la cola
    # de respuestas aún sin enviar ni reserva cupos para los registros descargados.
    daily_usage: DailyUsageDTO
    ## @brief Instante UTC con zona en que el servicio genera los metadatos de la página.
    # @details Sirve de referencia para daily_usage; no sustituye las revisiones
    # de cada registro ni representa por sí solo el corte histórico del bootstrap.
    generated_at: datetime
