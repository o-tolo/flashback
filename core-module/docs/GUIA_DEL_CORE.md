# Guía del Core: de los apuntes al siguiente repaso

[Inicio del módulo](../README.md) · [Mapa del código](MAPA_DEL_CODIGO.md) ·
[Contrato móvil](CORE_MOBILE_API.md)

Esta guía sigue los datos mientras atraviesan el Core. En cada recorrido
indicamos qué lo inicia, qué archivos intervienen, qué se guarda y qué queda
pendiente. Los nombres de funciones y rutas corresponden a la implementación;
los identificadores de los ejemplos son ilustrativos.

Puedes leerla de principio a fin o entrar por el recorrido que necesites:

| Quiero entender… | Empezar por… |
| --- | --- |
| Qué se ejecuta al iniciar y al recibir una petición | [Arranque](#3-qué-ocurre-al-arrancar) y [petición HTTP](#4-cómo-atraviesa-una-petición-el-core). |
| Cómo llegan a existir las preguntas | [Ingesta, cola y worker](#5-de-un-archivo-markdown-a-preguntas-disponibles). |
| Qué cambia cuando respondo y cómo se selecciona el siguiente repaso | [Respuestas y FSRS](#6-de-una-respuesta-del-estudiante-al-siguiente-repaso) y [planificación](#7-cómo-se-eligen-las-preguntas-del-día). |
| Cómo se sincronizan datos o se recupera un archivo | [Réplica móvil](#8-cómo-se-mantiene-al-día-el-cliente-móvil) y [SQLite y disco](#9-qué-guardamos-en-sqlite-y-qué-escribimos-en-disco). |

## 1. Qué hace cada componente

Supongamos que subimos unos apuntes sobre grafos. El Core registra el documento
y lo divide en fragmentos. Al solicitar generación, guarda trabajos en una cola.
Un worker externo recoge esos trabajos y devuelve preguntas. El Core valida
las preguntas y prepara su estado de repaso. Más adelante, cuando respondemos
una pregunta, registra la respuesta y calcula su próxima fecha de repaso.

| Componente | Qué recibe y qué decide |
| --- | --- |
| Cliente de estudio, como la aplicación Android | Descarga preguntas y estados, presenta opciones y conserva respuestas pendientes de enviar. Sus UUID permiten reintentar sin contarlas dos veces. |
| Core, en `core-module/` | Autentica peticiones, valida contenido, guarda datos, organiza trabajos, aplica respuestas y calcula FSRS. Es la autoridad del estado de repaso. |
| Worker externo | Reclama trabajos, ejecuta generación o evaluación y devuelve resultados. El Core comprueba qué resultado puede incorporarse. |
| Servicio remoto de embeddings | Convierte texto en vectores numéricos para buscar contenido parecido. El Core lo consulta mediante HTTP. |
| SQLite y sqlite-vec | Conservan entidades, relaciones, historial, cola, cambios para el móvil e índices de similitud. |
| Almacén Markdown | Conserva los materiales originales y las salidas legibles: preguntas, resúmenes y cuaderno del curso. |

```mermaid
flowchart LR
    Cliente[Cliente de estudio] -->|API HTTP| Core[Core FastAPI]
    Core -->|Estado e historial| DB[(SQLite y sqlite-vec)]
    Core -->|Materiales y proyecciones| MD[Archivos Markdown]
    Core -->|Texto para vectorizar| Emb[Servicio de embeddings]
    Worker[Worker externo] -->|Reclamar trabajo y entregar resultado| Core
    Worker -->|Generar o evaluar contenido| LLM[Modelo remoto]
```

El Core atiende peticiones y ejecuta los servicios que estas llaman. La cola
avanza cuando un worker la consulta; el reescaneo y las reparaciones tienen
operaciones explícitas. Tener la API arrancada no implica que haya un worker
generando contenido.

## 2. Los datos que encontraremos al leer el código

Las clases persistentes están en [`models.py`](../app/models.py). Esta cadena
explica las relaciones principales:

```text
ReviewGroup ── agrupa ──> Course ── contiene ──> Document ── contiene ──> DocumentChunk
                            │                                            │
                            └──────────────> Question <──────────────────┘
                                                │
                                                ├── QuestionState: estado de repaso actual
                                                └── ReviewLog: respuestas registradas
```

Una pregunta importada manualmente puede pertenecer a un documento sin tener
`chunk_id`. Por eso `source_document_id` permite conservar su procedencia aunque
no exista un fragmento asociado.

| Nombre | Qué representa y para qué se utiliza |
| --- | --- |
| `Course` | Una asignatura. `id` identifica su fila; `slug` identifica su ruta HTTP y carpeta. Pertenece a un grupo de repaso y puede tener varias etiquetas. |
| `ReviewGroup` | Un conjunto de asignaturas con `weight` y `enabled`. El peso distribuye turnos; `enabled` controla la participación automática. Existe el grupo inicial General. |
| `Document` | Un material Markdown registrado, con ruta relativa, hash, tipo de material y marcas de retirada o publicación pendiente. |
| `DocumentChunk` | Un fragmento: `content` contiene el texto, `heading_path` sus encabezados y `ordinal` su posición. `retired_at` permite retirarlo conservando referencias. |
| `Question` | Una pregunta con UUID. `payload` contiene enunciado, respuesta correcta, distractores y explicación. `status` indica si está activa, suspendida o marcada como obsoleta. |
| `QuestionState` | El estado de memoria de esa pregunta: estabilidad, dificultad, contadores y fechas. Su clave es el UUID de la pregunta. |
| `ReviewLog` | Un evento de respuesta. Su UUID identifica el evento, no la pregunta. Guarda acierto, tiempo de respuesta, valoración FSRS, instante de estudio y versión del planificador. |
| `ReviewReplayBase` | Un estado de partida para historiales heredados que no permiten reconstruir todo el progreso, con el corte temporal a partir del que podemos añadir respuestas. |
| `Job` | Un trabajo pendiente, reservado, terminado o fallido. `type` selecciona la operación y `payload` contiene la entrada del worker. |
| `JudgeDecision` | Una decisión de calidad o duplicidad, con motivo y contexto de reversión. Permite auditar y revertir suspensiones sin borrar historial. |
| `GeneratedArtifact` | El contenido confirmado de un resumen o cuaderno, su revisión y el estado de su publicación en disco. |
| `SyncChange` y `SyncMeta` | El registro ordenado de cambios para el móvil y los datos que validan sus cursores. |

Conviene separar `Question.status` de `QuestionState.state`. El primero decide
si el contenido está disponible para estudiar. El segundo indica la fase de
aprendizaje: `new`, `learning`, `review` o `relearning`. Suspender una pregunta
conserva el progreso y las respuestas que ya tuviera.

## 3. Qué ocurre al arrancar

El punto de entrada es `uvicorn app.main:app`. Seguimos este recorrido:

1. Python importa [`main.py`](../app/main.py) y evalúa `app = create_app()`.
2. `create_app` obtiene [`Settings`](../app/config.py). Sus campos leen el
   entorno: `DATA_DIR` selecciona el almacén y `USER_TIMEZONE` delimita los días.
3. [`make_engine`](../app/db.py) prepara el directorio de datos y construye el
   motor SQLAlchemy. Cada conexión física a SQLite carga sqlite-vec y activa WAL
   y las claves foráneas.
4. La aplicación guarda en `app.state` la configuración, el motor, la factoría
   de sesiones, el cliente de embeddings y `FSRSScheduler`. Son recursos de esta
   aplicación; cada petición obtiene su propia sesión de base de datos.
5. Registra autenticación, routers y manejadores de error. Puede atender peticiones.

La preparación del esquema ocurre **antes**, con `alembic upgrade head`.
`create_app` tampoco reescanea materiales ni solicita generación. Podemos
arrancar la API sin modificar automáticamente el contenido del almacén.

`GET /health` devuelve `{"status":"ok"}` sin consultar SQLite, el worker ni
embeddings. Comprueba que responde el proceso HTTP; para comprobar un recorrido
concreto hay que llamar a sus rutas.

## 4. Cómo atraviesa una petición el Core

Tomamos como ejemplo `POST /reviews`:

```text
Petición HTTP con X-Device-Token
  → security.DeviceAuthMiddleware.dispatch: identificar dispositivo
  → security.require_role: comprobar permiso de la operación
  → DTO de routers/reviews.py: validar cuerpo JSON
  → deps.get_session / get_settings / get_scheduler: resolver recursos
  → routers.reviews.post_reviews: adaptar petición y errores HTTP
  → services.reviews.apply_reviews: aplicar reglas y confirmar el lote
  → respuesta JSON
  → deps.get_session: cerrar la sesión en finally
```

La validación del cuerpo y la resolución de dependencias forman parte de la
preparación que realiza FastAPI antes de invocar la ruta. Las flechas muestran
responsabilidades, sin exigir un orden interno entre todas las dependencias.

[`security.py`](../app/security.py) lee `DATA_DIR/devices.conf` y reutiliza su
contenido hasta detectar un cambio de fecha de modificación. Cada línea asocia
un token a un rol. El middleware coloca el rol en `request.state.device_role`;
`require_role` decide si puede ejecutar la operación.

| Rol | Operaciones características |
| --- | --- |
| `review` | Consultar catálogo, descargar réplica, enviar respuestas, consultar planificación y estadísticas. |
| `sync` | Subir materiales Markdown por la API. |
| `worker` | Reclamar trabajos, renovar o liberar reservas y entregar resultados. |
| `admin` | Todas las anteriores y administración de contenido, generación y reparaciones. |

Solo `/health` es público. Un token ausente o desconocido produce 401; un rol
insuficiente, 403. Un cuerpo que incumple el esquema produce 422.

Los routers traducen HTTP a operaciones del dominio. Los servicios las realizan
y utilizan los modelos para persistirlas. Las dependencias de
[`deps.py`](../app/deps.py) proporcionan los recursos de la instancia actual.
Cerrar la sesión no confirma escrituras: cada recorrido realiza su `commit`
donde corresponda.

### Cómo reconocer una escritura confirmada

Estos términos aparecen en los recorridos de servicios y routers:

| Operación | Qué está ocurriendo |
| --- | --- |
| Crear una `Session` | Abrimos una unidad de trabajo para consultar entidades y preparar modificaciones. No es el motor compartido de la aplicación. |
| `session.add` | Incorporamos una entidad a la sesión para que se inserte al enviar los cambios a SQLite. |
| `session.flush` | Enviamos los cambios pendientes a SQLite dentro de la transacción actual. Podemos obtener identificadores y consultar esas filas sin haber confirmado todavía. |
| `BEGIN IMMEDIATE` | Reservamos la escritura antes de leer y modificar datos relacionados. En respuestas y resultados evita que dos escritores apliquen el mismo trabajo simultáneamente. |
| `session.commit` | Confirmamos la transacción. Los cambios dejan de ser pendientes; también pueden dispararse los callbacks que publican archivos. |
| `session.rollback` | Descartamos los cambios de la transacción no confirmada. Los archivos escritos fuera de SQLite requieren su propia recuperación. |

En las consultas paginadas y estadísticas también aparece `BEGIN`: fija una
vista consistente de la base durante esa lectura. Así, los datos y contadores
de una respuesta se calculan sobre el mismo estado visible.

## 5. De un archivo Markdown a preguntas disponibles

### Paso 1. Registrar los apuntes

`POST /courses` crea la asignatura y sus carpetas. Después,
`POST /courses/{slug}/documents` recibe el archivo. En
[`courses.upload_document`](../app/routers/courses.py) comprobamos nombre,
extensión `.md`, tamaño y codificación UTF-8. `material_type` determina la
carpeta: `note` usa `input/apuntes`, `exercise` usa `input/ejercicios` y `exam`
usa `input/pruebas`.

La ruta escribe el Markdown mediante sustitución atómica y llama a
[`ingest_document`](../app/services/ingest.py). Esta función registra o actualiza
`Document`, calcula el hash del archivo completo y lo divide en `DocumentChunk`.
El troceado respeta la estructura Markdown y evita cortar bloques indivisibles,
incluidos bloques matemáticos. Sus límites usan tokens estimados; un bloque
indivisible puede superar el máximo orientativo.

Al subir contenido idéntico, podemos conservar fragmentos y reintentar embeddings
pendientes. Si cambia, utilizamos hashes para reconocer fragmentos conservados,
retiramos los desaparecidos y suspendemos sus preguntas de origen. Conservamos
estados e historial. Si recuperamos el origen, solo restauramos automáticamente
las suspensiones atribuibles a su retirada.

La ingesta intenta vectorizar fragmentos con
[`EmbeddingClient`](../app/services/embeddings.py). Si el servicio no responde,
el contenido puede quedar registrado con vectorización pendiente. La subida
por sí sola no encola preguntas.

### Paso 2. Solicitar generación

`POST /generation` recibe `document_ids` y llama a `enqueue_generation`.
Crea trabajos `generate_chunk` para fragmentos vigentes, evitando duplicar los
ya pendientes o reservados. Su `commit` confirma la cola antes de responder.

La alternativa
`POST /courses/{slug}/documents/{document_id}/generate-more?n=2` prioriza
fragmentos con menor cobertura. `n=2` solicita hasta dos **trabajos**; cada
resultado puede contener varias preguntas.

[`generation_payload`](../app/services/generation.py) prepara la entrada del
worker. `content` es el fragmento que debe cubrir; `heading_path` y `language`
mantienen su contexto. `background_before` y `background_after` añaden vecinos;
`avoid` reúne enunciados existentes para reducir repeticiones. Encolar guarda
esa entrada; el worker realizará la inferencia.

### Paso 3. Reservar y ejecutar un trabajo

El worker hace `POST /jobs/claim` con `worker_id`. En
[`services/jobs.py`](../app/services/jobs.py), `claim` recupera reservas vencidas
y reserva atómicamente un trabajo. Atiende la prioridad más alta y desempata por
antigüedad. La respuesta contiene `job` o `null` si no hay trabajo disponible.

```text
pending → claimed → done
             │
             ├─ release → pending, devolviendo el intento consumido
             └─ reserva vencida → pending o failed según attempts
```

`claimed_by` identifica al worker de la reserva, `lease_expires_at` indica hasta
cuándo está reservada y `attempts` cuenta reclamaciones consumidas. Por defecto
la reserva dura cinco minutos y el límite es de tres intentos. `heartbeat`
permite renovarla. Recuperamos reservas vencidas al reclamar trabajo; no depende
de un temporizador de esta API. Su caducidad no invalida por sí sola un resultado
tardío.

### Paso 4. Validar e incorporar el resultado

El worker entrega `POST /jobs/{job_id}/result`. Para generación, el valor del
campo `result` tiene esta forma:

```json
{
  "questions": [{
    "statement": "¿Cuántos extremos tiene una arista de un grafo simple?",
    "answer": "Dos",
    "distractors": ["Uno", "Tres", "Cuatro"],
    "explanation": "La arista conecta dos vértices distintos."
  }]
}
```

El cuerpo HTTP completo también incluye `worker_id`. El Core asigna los UUID
de las preguntas generadas.

En [`routers/jobs.py`](../app/routers/jobs.py), `result` abre `BEGIN IMMEDIATE`
para aplicar el resultado y terminar el trabajo en la misma transacción.
[`process_result`](../app/services/results.py) selecciona el procesador según
`Job.type`. Para `generate_chunk`:

1. Comprueba que el fragmento y la entrada del trabajo siguen vigentes.
2. Valida todas las preguntas con [`validate_mcq`](../app/services/mcq.py):
   enunciado y respuesta no vacíos, suficientes distractores distintos entre sí
   y distintos de la respuesta correcta.
3. Busca similitud con preguntas activas del mismo curso. Con los umbrales
   predeterminados, más de `0.88` produce descarte auditado; entre `0.78` y `0.88`,
   incluidos ambos, solicita un juez de duplicidad; por debajo, acepta. Si falta
   el embedding, puede incorporar la pregunta y dejar pendiente la comprobación
   vectorial.
4. Para cada pregunta aceptada, crea `Question` y `QuestionState` juntos mediante
   [`create_reviewable_question`](../app/services/questions.py). Conserva los
   descartes suspendidos con su decisión de auditoría.
5. Encola los jueces correspondientes y marca pendiente la proyección Markdown.
6. La ruta marca `Job.status = "done"` y confirma los cambios. Después intenta
   publicar el archivo de preguntas.

Reenviar un trabajo terminado devuelve `already_done` sin crear otras preguntas.
Un resultado inválido revierte su aplicación y registra el trabajo como fallido;
puede entregarse después una corrección si el origen sigue siendo aplicable.

`judge_qa` y `judge_dedup` usan la misma vía de recepción.
[`services/judges.py`](../app/services/judges.py) registra las decisiones;
un veredicto negativo puede suspender la pregunta conservando el progreso.
La reversión administrativa comprueba otras causas de suspensión antes de
reactivarla.

## 6. De una respuesta del estudiante al siguiente repaso

El cliente registra acierto, duración e instante de estudio. Crea un UUID para
ese evento y lo conserva al reintentar. `id` pertenece a la respuesta;
`question_id` identifica la pregunta:

```json
{
  "reviews": [{
    "id": "6fc7b9e6-69f6-47db-983d-0cebc0a83127",
    "question_id": "39fd3987-6856-4972-a509-435a6d1126fd",
    "correct": true,
    "elapsed_ms": 6500,
    "reviewed_at": "2026-10-23T17:20:00+02:00"
  }]
}
```

La pregunta debe existir para aplicar el ejemplo. La API admite lotes de 1 a 500
respuestas, booleanos y enteros estrictos, duraciones de cero a 86 400 000 ms e
instantes con zona entre el año 2000 y cinco minutos después del presente del
servidor.

Seguimos [`apply_reviews`](../app/services/reviews.py):

1. Abre `BEGIN IMMEDIATE` para serializar la recepción del lote.
2. Normaliza los instantes a UTC y busca el UUID. Si ya existe con el mismo
   contenido, devuelve `duplicate`; si difiere, devuelve `conflict` conservando
   el registro original.
3. Comprueba que existe el estado de la pregunta. Si falta, devuelve
   `unknown_question`. Una pregunta suspendida con estado puede aceptar una
   respuesta pendiente sin reactivarse.
4. Convierte acierto y duración a una valoración y guarda `ReviewLog`. `flush`
   hace visible el UUID a los siguientes elementos del lote.
5. Reconstruye una vez el estado de cada pregunta afectada y actualiza
   `QuestionState`.
6. Confirma logs y estados aceptados y devuelve un resultado por elemento.
   Un error de almacenamiento que impida confirmar revierte el lote.

El cliente usa el resultado individual para decidir qué retirar de su cola:

| `status` | `acknowledged` | Qué significa para ese evento |
| --- | --- | --- |
| `applied` | `true` | Se ha incorporado al historial. |
| `duplicate` | `true` | Ya se había incorporado con el mismo contenido. |
| `unknown_question` | `true` | No existe un estado al que aplicarlo; el rechazo es definitivo para ese envío. |
| `conflict` | `false` | El contenido contradice ese UUID o queda antes de un checkpoint; requiere resolver el conflicto. |

Un rechazo semántico de una entrada puede convivir con otras entradas aceptadas
en el mismo lote. Si el esquema de la petición es inválido, la ruta no aplica el
lote. Si falla la confirmación por almacenamiento, devuelve un error de lote y
el cliente puede reenviar todos sus UUID conservando su contenido original.

### Cómo se obtiene la valoración

Con los valores predeterminados de `Settings`, `map_rating` aplica:

| Respuesta | Valoración guardada | Valor numérico para FSRS |
| --- | --- | --- |
| Incorrecta, con cualquier duración válida | `again` | 1 |
| Correcta y menos de 4 000 ms | `easy` | 4 |
| Correcta y de 4 000 a 12 000 ms, incluidos ambos extremos | `good` | 3 |
| Correcta y más de 12 000 ms | `hard` | 2 |

El ejemplo de 6 500 ms guarda `good`. El planificador recibe ese valor, el estado
anterior y el instante de estudio; calcula estabilidad, dificultad y nueva fecha.

### Por qué reconstruimos el historial

Dos dispositivos pueden enviar respuestas en distinto orden. El orden de llegada
no tiene por qué coincidir con el de estudio. Por eso
[`replay_question`](../app/services/replay.py) ordena por `(reviewed_at, id)` y
aplica sucesivamente [`FSRSScheduler.schedule`](../app/scheduler/fsrs.py).
Utiliza la valoración guardada y la versión histórica del planificador,
`bitacora-fsrs-5-v1`.

Si recibimos primero una respuesta del martes y después otra del lunes,
reconstruimos lunes → martes. Reenviar un evento no añade otro paso.
`reviewed_at` sitúa el estudio; `received_at` conserva cuándo lo recibió el Core.
La API exige zona; SQLite guarda UTC sin offset para conservar compatibilidad.

Si un estado heredado no se reconstruye fielmente con sus logs, conservamos
un `ReviewReplayBase`. Las respuestas anteriores o iguales al corte devuelven
`conflict` con `legacy_before_checkpoint`, preservando el progreso existente.

### Cómo leer el estado resultante

| Campo de `QuestionState` | Significado |
| --- | --- |
| `stability` | Escala de tiempo de la memoria, en días. Interviene en la estimación de recuerdo y el intervalo siguiente. |
| `difficulty` | Dificultad estimada: cero en el estado inicial; las actualizaciones FSRS la sitúan entre 1 y 10. |
| `due` | Instante a partir del que corresponde repasar. |
| `state` | Fase: nueva, aprendizaje, repaso o reaprendizaje. |
| `reps` | Número de respuestas incorporadas al estado reconstruido. |
| `lapses` | Número de valoraciones `again` incorporadas. |
| `last_review` | Instante de la última respuesta según el orden de estudio. |

`again` programa otro intento a diez minutos. Las demás valoraciones programan
al menos un día. Consultar o descargar preguntas no modifica estos contadores.

## 7. Cómo se eligen las preguntas del día

`GET /questions/due` entra en [`routers/planning.py`](../app/routers/planning.py)
y llama a [`build_daily_plan`](../app/services/planning.py):

1. Seleccionamos asignaturas según filtros. La selección automática excluye
   grupos deshabilitados; la manual exige filtros explícitos y puede incluirlos.
2. Reunimos preguntas activas con MCQ y estado válidos: nuevas disponibles y
   repasos cuya fecha `due` haya llegado.
3. Calculamos el uso del día por `ReviewLog.reviewed_at`, delimitado mediante
   `USER_TIMEZONE`. Un cambio de hora puede producir días de 23 o 25 horas.
4. Restamos uso a los presupuestos globales: por defecto 50 respuestas
   planificables y, dentro de ellas, hasta 20 preguntas estrenadas ese día.
5. Seleccionamos primero repasos y después nuevas. `weighted_group_at` reparte
   turnos por pesos entre grupos con candidatos. Dentro del grupo alternamos
   asignaturas si hay alternativas y priorizamos menor estimación de recuerdo.

`retrievability` estima si podemos recordar ahora; un valor menor indica mayor
urgencia. `absolute_slot`, calculado con la fecha local y respuestas del día,
hace avanzar el reparto entre grupos en vez de reiniciarlo por el mismo grupo.

Los presupuestos limitan la planificación; una respuesta válida puede aceptarse
aunque estén agotados. Descargar el plan no consume cuota ni reserva preguntas.

[`services/stats.py`](../app/services/stats.py) usa las mismas referencias
temporales. La cobertura cuenta fragmentos vigentes con al menos una pregunta
activa, válida y con estado. La racha principal exige la meta diaria de
respuestas —20 por defecto—; la racha de días con alguna actividad es otro
contador. Meta diaria y presupuesto máximo son campos distintos.

## 8. Cómo se mantiene al día el cliente móvil

`GET /sync/bootstrap` y `GET /sync/changes` llaman a
[`read_page`](../app/services/mobile_sync.py). Este recorrido es independiente
de editar Markdown o reescanear materiales.

Los triggers SQLite de [`sync_schema_v1.py`](../app/sync_schema_v1.py) guardan
en `SyncChange` una captura de las entidades publicables cuando cambian. El
registro se confirma en la misma transacción que la modificación original.
`seq` ordena esas capturas mediante un número creciente.

```text
Modificar pregunta o estado
  → trigger SQLite guarda SyncChange
  → commit de la modificación y del cambio
  → cliente pide /sync/changes con su cursor
  → aplica registros más recientes y conserva next_cursor
```

### Primera descarga: bootstrap

La primera página fija `watermark`, el último `seq` visible. Las siguientes
mantienen ese corte y devuelven la última captura de cada entidad hasta él.
Los cambios ocurridos durante la descarga se recuperan después mediante
`changes_cursor`. Seguimos `next_cursor` mientras `has_more` sea verdadero.

Una página puede contener cero registros y tener `has_more=true`: algunas
capturas se filtran al construir la vista pública. El cursor avanza igualmente;
el cliente se guía por `has_more`, no por el tamaño de `records`.

### Descargas posteriores: changes

El cliente envía el cursor recibido. Cada registro contiene una revisión y la
entidad completa o una baja lógica (`deleted`, también llamada tombstone).
Aplica una revisión solo si supera la que conserva para esa entidad. También
guarda la revisión de una baja para que una página repetida no resucite datos.

La réplica publica cursos, grupos, preguntas estudiables y estados, además de
parámetros y uso diario. Incluye la respuesta correcta para estudiar sin
conexión. Trabajos, vectores y credenciales quedan fuera de ese contrato.

Los cursores están firmados y vinculados a la época del almacén y a la
configuración publicada. El cliente los conserva tal como los recibe. Si la
API exige repetir bootstrap, reconstruye la réplica manteniendo sus respuestas
pendientes. Después de enviarlas a `/reviews`, descarga los estados FSRS
confirmados. Los campos y errores están en el [contrato móvil](CORE_MOBILE_API.md).

## 9. Qué guardamos en SQLite y qué escribimos en disco

`DATA_DIR` contiene los datos persistentes, separado del código fuente.
`<slug>`, `<document_id>` y `<nombre>` representan valores reales:

```text
DATA_DIR/
├── bitacora.db
├── bitacora.db-wal y bitacora.db-shm    # auxiliares cuando SQLite los usa
├── devices.conf                       # tokens del servidor y roles
├── courses/<slug>/
│   ├── course.yaml                     # nombre y descripción
│   ├── input/
│   │   ├── apuntes/<nombre>.md
│   │   ├── ejercicios/<nombre>.md
│   │   └── pruebas/<nombre>.md
│   └── output/
│       ├── questions/<document_id>/<nombre>-questions.md
│       ├── summaries/<document_id>/summary.md
│       └── scratchpad/course.md
└── archive/courses/<slug>-<uuid>/       # carpetas de cursos vacíos retirados
```

| Dato | Dónde se conserva y cómo se utiliza |
| --- | --- |
| Texto original | En `input/`. La ingesta lo transforma en documentos y fragmentos registrados en SQLite. |
| Preguntas, estados, respuestas y decisiones | En SQLite. La proyección de preguntas permite leerlas y preparar una importación manual de cambios. |
| Resumen y cuaderno | El contenido confirmado está en `GeneratedArtifact`; sus archivos se pueden volver a publicar desde ese contenido. |
| Índices de similitud | En las tablas virtuales `vec_chunks` y `vec_questions`, consultadas con SQL de sqlite-vec. |
| Etiquetas y grupos | En SQLite; `course.yaml` no contiene toda la configuración relacional del curso. |

### Qué significa que una proyección esté pendiente

[`projection.py`](../app/services/projection.py) prepara el archivo de preguntas.
Marca `Document.projection_dirty` dentro de la transacción y registra un callback
para después del `commit`. Entonces abre otra sesión, escribe un temporal,
sincroniza su contenido y sustituye el archivo de destino.

Si falla el disco, las preguntas pueden estar confirmadas en SQLite mientras su
archivo sigue pendiente. `projection_error` conserva el fallo. La reparación
publica el contenido confirmado sin pedir generación al worker.
[`artifacts.py`](../app/services/artifacts.py) aplica este principio a resúmenes
y cuadernos.

SQLite y el sistema de archivos no comparten una transacción. En una subida,
el original se escribe antes de confirmar la ingesta: si esta falla, el
reescaneo permite reconciliarlo. En una salida, confirmamos primero en SQLite
y mantenemos la marca pendiente hasta publicar.

### Tres operaciones que conviene distinguir

| Operación | Entrada y efecto |
| --- | --- |
| `POST /admin/rescan` | Lee materiales y reconcilia documentos, fragmentos y retiradas. Detecta archivos copiados o editados fuera de la API. Confirma por documento, no en una única transacción para el almacén completo. |
| `POST /courses/{slug}/sync` | Importa el frontmatter YAML del archivo de preguntas. Valida el conjunto del curso, conserva UUID y progreso y suspende preguntas retiradas de la proyección. Editar solo el cuerpo legible no cambia el contenido importado. |
| `GET /sync/bootstrap` y `GET /sync/changes` | Descargan la réplica pública. No importan ediciones de los archivos de preguntas. |

### Resúmenes y cuaderno

`POST /courses/{slug}/documents/{document_id}/summarize` encola
`summarize_document`. `POST /courses/{slug}/scratchpad` encola
`update_scratchpad` con resúmenes y contenido anterior del cuaderno.

Los trabajos conservan versiones de origen y revisión conocida del artefacto.
Al recibirlos, `store_artifact` comprueba esas referencias. Si otro resultado o
un cambio de origen los dejó desactualizados, devuelve conflicto en vez de
sobrescribir contenido vigente. Un resultado válido queda en SQLite con una
nueva revisión y se publica después del `commit`.

## 10. Dónde mirar cuando el recorrido se interrumpe

| Lo que observamos | Qué comprobar y dónde seguir el código |
| --- | --- |
| La API responde pero devuelve 401 o 403 | Token, rol y `DeviceAuthMiddleware` / `require_role` en `security.py`. |
| Documento registrado sin preguntas | Solicitud de generación, filas `Job` y worker que consulta `/jobs/claim`. Ingerir y generar son pasos distintos. |
| Material sin vectores | Servicio de embeddings y marcas `embedded_at`. `/admin/embeddings/retry` reintenta preguntas pendientes; la ingesta también reintenta fragmentos pendientes. |
| Resultado del worker termina en 422 | Validación, `Job.error` y procesador del tipo en `services/results.py`. |
| Pregunta que desaparece del estudio | `Question.status`, validez del MCQ, estado, procedencia vigente y decisiones negativas. |
| Envío repetido de respuestas | UUID y `outcomes`. `duplicate` confirma un evento existente; `conflict` indica una incompatibilidad que impide aceptarlo como el mismo evento. |
| Preguntas confirmadas sin su archivo | `GET /admin/integrity/projections`; reintentar con `POST /admin/integrity/projections/repair`. |
| Resumen o cuaderno pendiente en disco | `GET /admin/integrity/artifacts`; reintentar con `POST /admin/integrity/artifacts/repair`. |
| Pregunta activa o con historial sin estado | `GET /admin/integrity/question-states`; `POST /admin/integrity/question-states/repair` reconstruye solo los ausentes. |
| El móvil debe descargar de nuevo | Error del cursor y reglas de bootstrap del contrato, conservando respuestas pendientes. |

Las reparaciones requieren `admin`. Para migrar o restaurar, sigue
[Migración y backup](MIGRACION_BACKUP.md): explica la copia consistente de SQLite
y archivos y la renovación de época de sincronización después de restaurar.

## 11. Orden recomendado para leer el código

1. [`main.py`](../app/main.py), [`config.py`](../app/config.py) y
   [`deps.py`](../app/deps.py): qué se construye al arrancar y qué recibe la petición.
2. [`models.py`](../app/models.py): distinguir documento, pregunta, estado y evento.
3. [`routers/reviews.py`](../app/routers/reviews.py) →
   [`services/reviews.py`](../app/services/reviews.py) →
   [`services/replay.py`](../app/services/replay.py) →
   [`scheduler/fsrs.py`](../app/scheduler/fsrs.py): seguir una respuesta hasta su
   próxima fecha de repaso.
4. [`routers/courses.py`](../app/routers/courses.py) →
   [`services/ingest.py`](../app/services/ingest.py) →
   [`services/generation.py`](../app/services/generation.py): seguir el material
   hasta la cola.
5. [`routers/jobs.py`](../app/routers/jobs.py) →
   [`services/results.py`](../app/services/results.py) →
   [`services/projection.py`](../app/services/projection.py): seguir el resultado
   hasta SQLite y Markdown.
6. [`services/planning.py`](../app/services/planning.py) y
   [`services/stats.py`](../app/services/stats.py): selección y actividad.
7. [`services/mobile_sync.py`](../app/services/mobile_sync.py) y
   [`sync_schema_v1.py`](../app/sync_schema_v1.py): seguir una modificación hasta
   la réplica del cliente.

El [mapa de pruebas](MAPA_DEL_CODIGO.md#pruebas) localiza los escenarios de cada
recorrido, sus reintentos y sus condiciones de fallo.
