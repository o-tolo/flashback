# Bitácora — Prompt de implementación del Módulo Central (para Kimi Code)

> **Instrucciones de uso de este documento:** este archivo es el prompt completo del proyecto. Pega la Parte 1 (contexto y decisiones) al inicio de la sesión con Kimi Code y luego trabaja los hitos de la Parte 3 de uno en uno, pegando cada hito cuando toque. No implementes hitos futuros antes de tiempo. Si una decisión de la Parte 1 entra en conflicto con algo, la Parte 1 manda.

---

# PARTE 1 — Contexto, stack y decisiones vinculantes

## 1.1. Qué estamos construyendo

**Bitácora** es un sistema personal de repaso para combatir el olvido de material estudiado. Este prompt cubre únicamente el **módulo central (Core)**: un servidor autoalojado, monousuario, que actúa como **orquestador de estado y persistencia**. El Core:

- Almacena y organiza apuntes en Markdown agrupados por **asignaturas** (una asignatura es una abstracción de "dominio de conocimiento": puede ser una asignatura universitaria o simplemente "algo-trading").
- Trocea los apuntes en fragmentos semánticos, los indexa vectorialmente y gestiona una **cola de trabajos** de generación de preguntas de repaso.
- **No ejecuta ningún modelo localmente.** El LLM vive en el *worker* (un servicio persistente en el PC con GPU, con su propia interfaz web de control, que puede estar detenido gran parte del tiempo) y el modelo de embeddings vive también en ese PC como servicio HTTP. El Core consume ambos solo por red y tolera que estén apagados: la cola acumula trabajos y la vectorización se difiere.
- Ejecuta el algoritmo de repetición espaciada **FSRS** (implementación propia, ver decisión 24) y sirve las sesiones de repaso a una futura app móvil (PWA) vía API REST.

Todo cliente (worker, PWA, agente de sincronización de carpetas) habla con el Core exclusivamente por su API REST.

## 1.2. Stack tecnológico fijado

- **Python 3.12+**, **FastAPI** + uvicorn.
- **SQLAlchemy** (ORM) + **Alembic** (migraciones).
- **SQLite** en modo WAL, con `PRAGMA foreign_keys=ON` y `PRAGMA synchronous=NORMAL`, y la extensión **sqlite-vec** para búsqueda vectorial (las tablas virtuales `vec0` se crean con SQL crudo dentro de las migraciones de Alembic, porque el autogenerate no las detecta).
- **Embeddings por HTTP**: `jina-embeddings-v5-text-small` (677M parámetros, multilingüe, 1024 dimensiones con truncado Matryoshka) servido desde el PC con GPU (Ollama o llama.cpp según disponibilidad del modelo; ver decisión 20). El Core solo hace llamadas HTTP (httpx); no instala ninguna librería de inferencia.
- **mistletoe** o **markdown-it-py** para el parseo AST de Markdown.
- **Planificador de repetición implementado en el propio repositorio** (las fórmulas FSRS-5 son públicas y cortas) tras una interfaz `Scheduler`. No se usa el paquete `fsrs` (decisión 24).
- **pydantic** / **pydantic-settings** para configuración.
- **pytest** + TestClient de FastAPI para tests.
- No añadir más dependencias sin justificarlo. Nada de Redis, Postgres, Docker (en el Core) ni brokers de colas: la cola es una tabla SQLite.

## 1.3. Decisiones de diseño vinculantes

Estas decisiones ya están tomadas. No las reabras; si crees que una es un error, coméntalo antes de desviarte.

1. **Carpeta raíz única** (variable de entorno `DATA_DIR`) que contiene todo lo que la aplicación necesita: el archivo de base de datos y las carpetas de asignaturas. Copiar esa carpeta = backup completo. En la base de datos solo se guardan **rutas relativas** a la raíz, nunca absolutas.
2. **Markdown como fuente de verdad para los apuntes** (lo que hay en `input/`). La base de datos es un índice derivado de esos archivos; nunca al revés.
3. **Las relaciones se almacenan en el lado hijo** (cada pregunta guarda su asignatura; cada documento guarda su asignatura). No existen columnas tipo array: "las preguntas de una asignatura" es una consulta, no un campo.
4. **Etiquetas**: tabla propia con relación muchos-a-muchos con asignaturas (una etiqueta puede agrupar varias asignaturas: "física" → {electrodinámica, mecánica}).
5. **Sin prioridad por pregunta ni impulso por asignatura.** La selección de qué repasar es un **filtro manual de asignaturas al construir la sesión** (una, varias o todas). El orden dentro de la sesión lo decide el planificador por urgencia de memoria. No existe ningún campo de posición ni de peso.
6. **Una única respuesta correcta por pregunta** (la idea de doble respuesta correcta quedó descartada).
7. **Distractores extra muestreados**: cada pregunta almacena ~5 distractores; al servirla en una sesión, el Core elige 3 al azar, los mezcla con la correcta y baraja. El muestreo ocurre en el Core al servir, no al generar.
8. **Detección de archivos**: la subida por API ingiere inmediatamente. Los archivos copiados por el explorador se detectan **únicamente** mediante un endpoint de re-escaneo manual (`POST /admin/rescan`). No hay escaneo automático al arrancar ni vigilante de ficheros.
9. **Indexación automática, generación manual.** Indexar (trocear; vectorizar si el servicio de embeddings está disponible, diferir si no — decisión 20) es barato e idempotente y ocurre siempre automáticamente. Encolar trabajos de generación (que consumen horas de GPU) requiere **confirmación manual del usuario por lote** (endpoint explícito de "generar material para estos documentos").
10. **Detección de cambios por hash de fragmento, sin embeddings.** Al re-trocear un documento editado, se comparan los conjuntos de hashes de fragmentos viejos y nuevos: los hashes desaparecidos indican fragmentos modificados → sus preguntas (localizadas por su `chunk_id`, la columna de procedencia) se **suspenden automáticamente** (reversible); los hashes nuevos indican fragmentos a (re)generar → se encolan solo tras la confirmación manual de la decisión 9. Hash SHA-256 exacto por defecto; opción configurable de hashear texto normalizado (minúsculas, espacios colapsados, sin puntuación) para ignorar erratas.
11. **Aprobación automática con juez a posteriori.** Las preguntas nacen en estado **activa** (no hay fase de borrador). Un trabajo de tipo juez (`judge_qa`) revisa una **muestra del 25%** (configurable) de las preguntas generadas, con **contexto limpio** (solo la pregunta y su fragmento fuente, sin restos del prompt de generación), y devuelve un veredicto: válida o inválida con motivo. Veredicto inválido → la pregunta se **suspende** (conserva su historial de repaso) y la decisión queda registrada y es reversible.
12. **Deduplicación por bandas de similitud coseno** contra las preguntas existentes de la misma asignatura: `> 0.88` → descarte automático (registrado); `0.78 – 0.88` → se encola un trabajo `judge_dedup` para que el LLM arbitre si es duplicada (decisión registrada y auditable); `< 0.78` → aceptación directa. Umbrales configurables.
13. **Cola pull con contratos temporales (leases).** El worker reclama trabajos; el Core no empuja nada. El claim es **una única sentencia atómica** (UPDATE...WHERE id = (SELECT...)RETURNING), nunca SELECT-then-UPDATE. Lease de 5 minutos, renovable mediante **heartbeat** (solo si el `claimed_by` coincide). Los leases caducados se devuelven a `pending` al procesarse el siguiente claim. Máximo 3 intentos → `failed`. Un **resultado tardío se acepta** si el trabajo no está ya `done` (la deduplicación absorbe colisiones). El worker puede además **liberar voluntariamente** un trabajo reclamado (`release`), que vuelve a `pending` sin consumir intento.
14. **Prioridades de cola**: generación confirmada manualmente = 10, trabajos de juez = 5, importación masiva = 0. FIFO dentro de cada nivel (`priority DESC, created_at ASC`). Toda inferencia del LLM (generación y juicios) viaja por esta cola: el Core no tiene GPU y la cola es el único transporte hacia el worker; la política (qué se juzga, con qué umbrales) vive siempre en el Core.
15. **Contenido y estado de repaso separados**: el texto de la pregunta vive en `questions`; el estado del planificador vive en `question_states`. Editar el texto de una pregunta jamás toca su progreso de memorización.
16. **Proyección a disco editable**: cada pregunta activa se proyecta a `output/questions/<documento>-questions.md` con frontmatter YAML que incluye su UUID y su fragmento de origen. La sincronización inversa (editar el archivo a mano) es **solo manual** (endpoint/CLI de sincronización), nunca un watcher. Reglas: UUID conocido con texto distinto → actualizar solo el payload; UUID desconocido → importar como pregunta creada manualmente; pregunta en BD sin bloque en el archivo → suspender, nunca borrar.
17. **Autenticación por tokens por dispositivo (y nada más)**: archivo `devices.conf` en la raíz (texto plano, solo servidor) que asocia un token aleatorio largo a cada dispositivo con un **rol** (`review`, `sync`, `worker`, `admin`). Un middleware comprueba la cabecera `X-Device-Token` en cada petición (una comparación de cadenas por petición; no hay procesos en segundo plano, rate limiting ni capas extra). Advertencia operativa: si el API se expone a Internet (ruta No-IP), este token es la única barrera — que sea largo y aleatorio no es opcional.
18. **Idioma por documento** (código ISO 639-1, por defecto `es`) en el esquema desde el inicio: prepara el multi-idioma futuro sin implementar traducción ahora.
19. **Resúmenes y scratchpad** (memoria a largo plazo del curso) son tipos de trabajo (`summarize_document`, `update_scratchpad`) que reusan la misma cola; el worker devuelve texto y **el Core escribe los archivos** en `output/`. Se implementan en el hito M7, no antes.
20. **Embeddings como servicio HTTP remoto y diferible.** El modelo `jina-embeddings-v5-text-small` se sirve desde el PC con GPU (la misma máquina que aloja el LLM del worker). El Core nunca carga modelos: solo llama a `EMBEDDING_BASE_URL`. Consecuencia estructural: la vectorización es **diferible** — fragmentos y preguntas llevan `embedded_at` (nullable; NULL = pendiente) y un reintento perezoso completa lo pendiente cuando el servicio vuelve. Esto es seguro porque la deduplicación solo se necesita al recibir resultados del worker (momento en que ese PC está encendido por definición) y la búsqueda semántica futura no bloquea nada. Para deduplicación (similitud simétrica) ambos textos se vectorizan con el prefijo `Document:` (adaptador de text-matching del modelo); la futura búsqueda usará `Query:` para la consulta y `Document:` para los pasajes.
21. **Reseñas idempotentes**: `POST /reviews` acepta **lotes**; cada reseña lleva un UUID generado por el cliente con constraint UNIQUE (los reintentos de la PWA offline son no-ops); se aceptan los timestamps del cliente (`reviewed_at`) y se registra además `received_at`.
22. **La racha se calcula contra la zona horaria almacenada del usuario**, no contra la del servidor ni UTC a pelo.
23. **Mapeo MCQ → planificador en el Core**: fallo → `Again`; acierto con tiempo > umbral lento (12 s por defecto) → `Hard`; acierto normal → `Good`; acierto < umbral rápido (4 s) → `Easy`. Umbrales configurables.
24. **Planificador propio tras una interfaz.** El algoritmo de repetición espaciada se implementa en el repositorio (FSRS-5 son unas pocas fórmulas públicas) detrás de una interfaz `Scheduler` (dado estado + valoración + instante → nuevo estado). Sin paquetes de caja negra: modificar el algoritmo en el futuro es editar un módulo propio. Además, `review_logs` conserva el historial crudo de todas las reseñas, de modo que cualquier algoritmo futuro puede recalcular todos los estados desde cero.

## 1.4. Estructura de la carpeta raíz (`DATA_DIR`)

```text
data/
├── bitacora.db                  # SQLite (única base de datos)
├── devices.conf                 # tokens por dispositivo (solo servidor)
└── courses/
    └── <slug-asignatura>/
        ├── course.yaml          # metadatos editables a mano
        ├── input/
        │   ├── apuntes/         # notas del usuario (.md)
        │   ├── ejercicios/      # futuro
        │   └── pruebas/         # futuro
        └── output/
            ├── questions/       # proyección editable de preguntas (.md)
            ├── summaries/       # resúmenes generados (M7)
            └── scratchpad/      # memoria a largo plazo del LLM (M7)
```

## 1.5. Modelo de datos (descrito, sin código)

Convenciones: claves primarias enteras autoincrementales salvo donde se indique; `created_at`/`updated_at` en todas las tablas de contenido; borrado en cascada desde asignatura hacia abajo.

- **courses** (asignaturas): `id`, `slug` (único, indexado; es el nombre de la carpeta), `name`, `description`.
- **tags** (etiquetas): `id`, `name` (único). Tabla intermedia **course_tags**: `course_id`, `tag_id`.
- **documents**: `id`, `course_id` (FK), `relative_path`, `material_type` (`note` | `exercise` | `exam`), `language` (defecto `es`), `content_hash` (SHA-256), con constraint UNIQUE (`course_id`, `relative_path`).
- **document_chunks** (fragmentos): `id`, `document_id` (FK), `ordinal`, `heading_path` (ruta de encabezados, ej. "Grafos > Recorridos > BFS"), `content`, `content_hash`, `embedded_at` (nullable — NULL = vectorización pendiente), con UNIQUE (`document_id`, `ordinal`).
- **questions** (preguntas): `id` (**UUID en texto**, es la clave primaria — necesario para la proyección a disco), `course_id` (FK), `chunk_id` (FK, **procedencia**: qué fragmento generó la pregunta; es lo que permite la suspensión selectiva de la decisión 10), `type` (`mcq`; esquema preparado para `definition`/`cloze` y para futuras flashcards como tipo separado), `payload` (JSON: enunciado, respuesta correcta, lista de ~5 distractores, explicación), `status` (`active` | `suspended` | `stale`), `embedded_at` (nullable — NULL = dedup/vectorización pendiente).
- **question_states** (estado del planificador, una fila por pregunta): `question_id` (FK, único), `stability`, `difficulty`, `due`, `state` (`new` | `learning` | `review` | `relearning`), `reps`, `lapses`, `last_review`.
- **review_logs**: `id` (**UUID generado por el cliente**, UNIQUE — idempotencia), `question_id` (FK), `rating`, `correct` (bool), `elapsed_ms`, `reviewed_at` (timestamp del cliente), `received_at`.
- **jobs** (cola): `id`, `type` (`generate_chunk` | `judge_qa` | `judge_dedup` | `summarize_document` | `update_scratchpad`), `course_id` (FK), `chunk_id` (FK, nullable según tipo), `payload` (JSON), `status` (`pending` | `claimed` | `done` | `failed`, indexado), `priority` (indexado), `claimed_by`, `lease_expires_at` (indexado), `attempts`, `error`.
- **judge_decisions** (registro auditable del juez): `id`, `kind` (`qa` | `dedup`), `question_id` (FK), `related_question_id` (FK, nullable — la pregunta parecida en arbitrajes dedup), `verdict`, `reasoning`, `job_id` (FK), `reverted` (bool).
- **Tablas vectoriales** (sqlite-vec, creadas con SQL crudo en migración): `vec_chunks` (rowid = chunk_id, embedding de `EMBEDDING_DIM` dimensiones) y `vec_questions` (rowid interno → question UUID, embedding de `EMBEDDING_DIM` dimensiones).

## 1.6. Contrato Core ↔ Worker (la frontera del módulo)

Cuatro endpoints, bajo rol `worker`:

- **`POST /jobs/claim`** — cuerpo: `{worker_id}`. Respuesta: un trabajo (con su payload completo) o "vacío". Semántica: primero requeue de leases caducados; luego claim atómico del pendiente de mayor prioridad y más antiguo; fija lease de 5 min e incrementa `attempts`.
- **`POST /jobs/{id}/heartbeat`** — cuerpo: `{worker_id}`. Renueva el lease (+5 min) solo si `claimed_by` coincide. El worker lo llama cada 60–90 s durante inferencias largas.
- **`POST /jobs/{id}/release`** — cuerpo: `{worker_id}`. Devuelve voluntariamente un trabajo reclamado a `pending` **sin consumir intento** (solo si `claimed_by` coincide). Soporta el botón "detener trabajo actual" de la interfaz del worker sin esperar a que caduque el lease.
- **`POST /jobs/{id}/result`** — cuerpo: `{worker_id, result}`. Acepta el resultado aunque el lease haya caducado, salvo que el trabajo ya esté `done`. Dispara el pipeline de recepción (validación → dedup → alta/proyección, o registro de decisión de juez).

Supuestos del worker (no se implementan en el Core; el Core no debe asumir más que esto): es un **servicio persistente en el PC con GPU** (docker o servicio del sistema) con su **propia interfaz web de control** (decidir cuántos trabajos ejecutar, detener el actual — esa política es local al worker y el Core la desconoce); LLM servido localmente (Ollama); concurrencia 1 (peticiones secuenciales al modelo); sin estado propio que importe.

## 1.7. Configuración (todo tunable vive aquí, nunca literal en código)

| Clave | Defecto | Significado |
| --- | --- | --- |
| `DATA_DIR` | `./data` | carpeta raíz |
| `CHUNK_MIN_TOKENS` / `CHUNK_MAX_TOKENS` | 150 / 700 | fusión/subdivisión del chunker |
| `DEDUP_DROP_THRESHOLD` / `DEDUP_JUDGE_THRESHOLD` | 0.88 / 0.78 | bandas de deduplicación |
| `JUDGE_QA_SAMPLING` | 0.25 | fracción de preguntas que audita el juez |
| `LEASE_MINUTES` | 5 | duración del contrato de trabajo |
| `JOB_MAX_ATTEMPTS` | 3 | intentos antes de `failed` |
| `NEW_QUESTIONS_PER_DAY` | 20 | cupo de preguntas nuevas por sesión |
| `SESSION_GOAL_MINUTES` | 20 | objetivo diario por defecto |
| `USER_TIMEZONE` | `Europe/Madrid` | para la racha |
| `FSRS_FAST_MS` / `FSRS_SLOW_MS` | 4000 / 12000 | umbrales de tiempo → Easy/Hard |
| `DISTRACTORS_STORED` / `DISTRACTORS_SHOWN` | 5 / 3 | muestreo de distractores |
| `HASH_NORMALIZED` | false | hash de fragmentos sobre texto normalizado |
| `PRIORITY_MANUAL` / `PRIORITY_JUDGE` / `PRIORITY_BULK` | 10 / 5 / 0 | niveles de prioridad de cola |
| `EMBEDDING_BASE_URL` | `http://gpu-pc:11434` | servicio HTTP de embeddings (PC con GPU) |
| `EMBEDDING_MODEL` | `jina-embeddings-v5-text-small` | modelo de embeddings |
| `EMBEDDING_DIM` | 1024 | dimensión del vector (Matryoshka permite 512/256 si hace falta; fija el esquema de las tablas vec0) |

---

# PARTE 2 — Comportamiento de los subsistemas (reglas, sin código)

## 2.1. Ingesta y escaneo

- **Subida por API** (`PUT /courses/{slug}/notes/{path}`): escribe el `.md` en disco, calcula SHA-256; si coincide con el registrado → no-op. Si es nuevo o cambió → trocear, vectorizar lo posible (decisión 20) y detectar fragmentos cambiados por diferencia de conjuntos de hashes (decisión 10). Responde con un resumen: fragmentos nuevos/modificados/intactos, preguntas suspendidas.
- **Re-escaneo manual** (`POST /admin/rescan`, solo cuando el usuario lo invoca): recorre `courses/*/input/`, reconcilia con la tabla `documents` (archivo nuevo → ingerir; hash distinto → re-ingerir; archivo desaparecido → marcar el documento como eliminado y suspender sus preguntas, reversible si reaparece).
- **Encolado de generación** (`POST /courses/{slug}/generate`, cuerpo: lista opcional de documentos): crea un trabajo `generate_chunk` por cada fragmento nuevo/modificado, con la prioridad correspondiente (10 si lo dispara el usuario, 0 para importación masiva). Nunca se encola nada sin pasar por este endpoint (decisión 9).

## 2.2. Chunker (particionado por AST)

- Parsear el Markdown a árbol; cada encabezado abre un límite de fragmento tentativo; mantener la pila de encabezados activos para construir `heading_path`.
- Fragmento < `CHUNK_MIN_TOKENS` → fusionar con el siguiente hermano. Fragmento > `CHUNK_MAX_TOKENS` → subdividir por párrafos completos.
- **Invariante obligatoria (testearla como propiedad, no con ejemplos):** para cualquier Markdown de entrada, la unión de los `content` de los fragmentos debe cubrir todo el texto no vacío del documento. El chunker jamás puede perder contenido silenciosamente.

## 2.3. Embeddings e índice vectorial

- El Core no carga modelos: vectoriza llamando al servicio HTTP configurado (`EMBEDDING_BASE_URL`, decisión 20). Toda fila con `embedded_at` NULL está **pendiente de vectorizar**; un reintento perezoso (al recibir resultados del worker, al procesar claims o al re-escanear) completa lo pendiente cuando el servicio está disponible.
- Para deduplicación (similitud simétrica) ambos textos se vectorizan con el prefijo `Document:`; la futura búsqueda semántica usará `Query:` para la consulta y `Document:` para los pasajes.
- Los vectores se insertan en `vec_chunks` / `vec_questions` cuando se calculan (no necesariamente en la misma transacción que la fila relacional) y entonces se fija `embedded_at`.

## 2.4. Cola de trabajos

- Claim atómico en una sola sentencia (decisión 13). Antes del claim, requeue de leases caducados; si `attempts` llega a `JOB_MAX_ATTEMPTS` → `failed` con el último error registrado.
- Payload de `generate_chunk` (lo compone el Core, el worker es un ejecutor tonto): texto del fragmento central (FOCUS), fragmentos anterior y posterior truncados a ~300 tokens (BACKGROUND, solo contexto), lista AVOID (últimas ~20 preguntas del documento + las ~10 más similares de la asignatura por embedding), idioma del documento, e instrucción de mezcla de formatos.
- Payload de `judge_qa`: la pregunta y su fragmento fuente, contexto limpio (decisión 11). Payload de `judge_dedup`: la pregunta candidata y la existente parecida, contexto limpio.

## 2.5. Recepción de resultados

- Validar el JSON del resultado (esquema: enunciado, correcta, distractores, explicación; índices en rango; opciones únicas). Si no valida → un reintento con el error devuelto al worker; si falla de nuevo → trabajo `failed`.
- Embedding de la pregunta y deduplicación por bandas (decisión 12). Si el servicio de embeddings no responde durante la recepción, la pregunta se da de alta igualmente con dedup diferido (`embedded_at` NULL) y la banda se evalúa cuando el servicio vuelva — **la recepción nunca se bloquea** por el vectorizador. Descartes y arbitrajes se anotan en `judge_decisions`.
- Pregunta aceptada → estado `active`, se crea su `question_state` (estado inicial del planificador), se inserta su vector en `vec_questions`, se proyecta a `output/questions/` (decisión 16) y se tira el dado del muestreo `JUDGE_QA_SAMPLING` para encolar o no un `judge_qa`.
- Resultados de jueces: veredicto inválido/duplicada → suspender la pregunta + registrar decisión. Endpoint `POST /admin/judge-decisions/{id}/revert` para revertir (reactiva la pregunta).

## 2.6. Sesiones de repaso y planificador

- **`GET /questions/due`** — parámetros: lista de slugs de asignaturas (o todas) y límite. Constructor de sesión: filtra por las asignaturas seleccionadas (decisión 5); vencidas primero, luego nuevas con cupo `NEW_QUESTIONS_PER_DAY`; **intercala asignaturas** (no bloques de una sola); ordena por urgencia del planificador.
- **Al servir cada pregunta**: muestrear `DISTRACTORS_SHOWN` de los `DISTRACTORS_STORED` almacenados, mezclar con la correcta y barajar (decisión 7).
- **`POST /reviews`** — acepta lotes de reseñas con UUID de cliente (idempotente, decisión 21). Por cada reseña: mapear resultado+tiempo a valoración (decisión 23), invocar la interfaz `Scheduler` (decisión 24) para actualizar `question_states`, insertar en `review_logs`.
- **`GET /stats/streak`** y **`GET /stats/overview`**: racha de días consecutivos cumpliendo el objetivo (`SESSION_GOAL_MINUTES` o N preguntas), calculada contra `USER_TIMEZONE` (decisión 22); el overview incluye preguntas activas/suspendidas por asignatura y cobertura (fragmentos sin preguntas activas).

## 2.7. Autenticación

Middleware que valida `X-Device-Token` contra `devices.conf`, y dependencias de rol por router (decisión 17): `/jobs/*` → `worker`; `/questions/due`, `/reviews`, `/stats/*` → `review`; subida de notas → `sync` o `admin`; consola y admin → `admin`. Sin rate limiting ni capas adicionales.

---

# PARTE 3 — Hitos de implementación

Trabaja los hitos en orden. **No des por terminado un hito sin que sus criterios de aceptación pasen como tests reales** (pytest + TestClient). Ante cualquier duda de diseño, consulta la Parte 1; si no está cubierta, pregúntame antes de improvisar.

## M0 — Cimientos

Proyecto FastAPI con estructura de paquetes (`api/`, `core/`, `models/`, `services/`), configuración por `pydantic-settings` con todas las claves de §1.7, engine SQLite con WAL + foreign keys + sqlite-vec cargado en el evento de conexión, Alembic inicializado, cliente HTTP del servicio de embeddings con manejo de "servicio no disponible".
**Aceptación:** `PRAGMA journal_mode` devuelve `wal`; la extensión sqlite-vec carga y una tabla `vec0` de `EMBEDDING_DIM` dimensiones admite insert/knn; el cliente de embeddings degrada sin excepción cuando el servicio está apagado; tests verdes.

## M1 — Modelos y CRUD base

Todos los modelos de §1.5 con sus migraciones (tablas vectoriales por SQL crudo). Endpoints CRUD de asignaturas y etiquetas; creación de la carpeta de asignatura en disco al crearla (con `input/apuntes`, `output/questions`, etc.).
**Aceptación:** crear asignatura crea su carpeta; las constraints UNIQUE y el borrado en cascada (asignatura → documentos → fragmentos → preguntas) funcionan según tests.

## M2 — Chunker, ingesta y re-escaneo

Parser AST y reglas de §2.2; ingesta idempotente por API; endpoint de re-escaneo manual; detección de cambios por hash con suspensión automática de preguntas de fragmentos desaparecidos (vía `chunk_id`, sin encolar regeneración: eso es confirmación manual).
**Aceptación:** (a) la invariante de no-pérdida del chunker se testea como propiedad con entradas variadas; (b) re-subir el mismo archivo es no-op; (c) editar un apartado de un apunte real solo marca como cambiados sus fragmentos y suspende sus preguntas; (d) un archivo copiado por el explorador aparece tras invocar el re-escaneo.

## M3 — Embeddings y deduplicación

Cliente HTTP del servicio de embeddings con vectorización diferida (`embedded_at`), inserción en `vec_chunks`/`vec_questions`, prefijos `Document:`/`Query:` según el caso de uso, y la función de bandas de §2.5 como unidad aislada y testeable.
**Aceptación:** (a) dos preguntas parafraseadas sobre el mismo concepto caen en zona roja/gris y una sobre otro concepto en verde; (b) la consulta k-NN tarda < 50 ms con 5.000 vectores de prueba; (c) con el servicio de embeddings caído, la ingesta y la recepción completan sin error dejando filas pendientes, que se vectorizan cuando el servicio vuelve.

## M4 — Cola de trabajos y autenticación

Endpoints del contrato §1.6 con la semántica exacta de la decisión 13 (incluido `release`); middleware de tokens con roles.
**Aceptación:** (a) test que simula un worker muerto a mitad de trabajo (reclama, no hace heartbeat) → el trabajo vuelve a `pending` tras el lease y conserva el intento; (b) el claim es atómico (test con dos claims concurrentes: jamás entregan el mismo trabajo); (c) un resultado tardío se acepta si el trabajo no está `done`; (d) `release` devuelve el trabajo a `pending` sin incrementar `attempts` y solo si `claimed_by` coincide; (e) los roles rechazan tokens incorrectos con 403.

## M5 — Recepción, jueces y proyección a disco

Pipeline completo de §2.5: validación, bandas, alta de preguntas, muestreo del juez QA, registro de decisiones con reversión; proyección a `output/questions/*.md` y sincronización inversa manual según decisión 16.
**Aceptación:** (a) pregunta generada → aparece en el `.md` con su UUID; (b) editar un distractor a mano y sincronizar → payload actualizado, `question_state` intacto; (c) borrar un bloque del archivo y sincronizar → pregunta suspendida, no borrada; (d) una decisión de juez revertida reactiva la pregunta.

## M6 — Sesiones, planificador y racha

Interfaz `Scheduler` con la implementación FSRS-5 propia (decisión 24); endpoints de §2.6 con el constructor de sesión (selección de asignaturas, intercalado, cupo de nuevas), muestreo de distractores al servir, reseñas por lotes idempotentes y mapeo tiempo→valoración.
**Aceptación:** (a) enviar el mismo lote de reseñas dos veces deja el estado idéntico; (b) la misma pregunta servida en dos sesiones muestra combinaciones de distractores potencialmente distintas (test estadístico); (c) la racha se calcula correctamente cruzando medianoche en `USER_TIMEZONE`; (d) el `due` de una pregunta cambia según las fórmulas del planificador tras cada reseña; (e) el scheduler es intercambiable: un scheduler ficticio de test puede inyectarse sin tocar los endpoints.

## M7 — Generación bajo demanda, cobertura y artefactos estáticos

`POST /courses/{slug}/documents/{id}/generate-more?n=K`: selecciona fragmentos ordenados por número de preguntas activas ascendente (huecos primero) y encola con lista AVOID acumulativa. `GET /courses/{slug}/coverage`. Tipos de trabajo `summarize_document` y `update_scratchpad` cuyos resultados el Core escribe en `output/summaries/` y `output/scratchpad/` (decisión 19).
**Aceptación:** con preguntas ya existentes, `generate-more` prioriza fragmentos sin preguntas y ninguna aceptada cae en zona roja por duplicar las viejas.

## M8 — Despliegue

Servicio systemd para el Core (uvicorn, `Restart=on-failure`); Caddy delante con el dominio dinámico y TLS automático; script de backup nocturno (copia consistente de SQLite con `.backup` + rsync de `DATA_DIR`). **Antes de configurar nada de red, comprobar CGNAT** (comparar la IP WAN del router con la IP pública vista desde fuera); si hay CGNAT, la vía No-IP + port forwarding es inviable y hay que usar VPN en malla.
**Aceptación:** el Core sobrevive a un reinicio del servicio sin intervención; el backup restaura una copia funcional en un directorio limpio.

---

## Nota final para Kimi Code

- Identificadores y código en inglés; textos de cara al usuario en español.
- Todo umbral, tasa, prioridad o ruta sale de la configuración de §1.7.
- Si en un hito descubres que falta una decisión de diseño, detente y pregúntala en vez de decidirla tú.
