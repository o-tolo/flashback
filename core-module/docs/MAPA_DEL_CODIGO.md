# Mapa del código del Core

[Inicio del módulo](../README.md) · [Guía de ejecución](GUIA_DEL_CORE.md)

Este mapa describe para qué sirve cada archivo de `app/` y cómo se relaciona
con el módulo. Para seguir el orden temporal de una operación, usa la guía de
ejecución; aquí puedes localizar su implementación y sus pruebas.

## Carpetas del módulo

| Ruta | Qué contiene y cuándo entrar |
| --- | --- |
| [`app/`](../app/) | Código ejecutable: API, reglas, modelos, acceso a datos y planificación. |
| [`app/routers/`](../app/routers/) | Entradas HTTP: cuerpos de petición, permisos, respuestas y adaptación de errores. |
| [`app/services/`](../app/services/) | Operaciones del dominio: ingesta, validación de resultados, respuestas, archivos y réplica. |
| [`app/scheduler/`](../app/scheduler/) | Estado, interfaz y cálculo FSRS. Recibe valores; no atiende HTTP ni abre sesiones SQLite. |
| [`alembic/`](../alembic/) | Infraestructura para ejecutar cambios de esquema versionados. |
| [`alembic/versions/`](../alembic/versions/) | Migraciones que actualizan bases existentes conservando datos y referencias. |
| [`tests/`](../tests/) | Escenarios de comportamiento, integración, fallos, concurrencia y compatibilidad. |
| [`tests/fixtures/`](../tests/fixtures/) | Esquema histórico y casos numéricos de referencia para migraciones, FSRS y planificación. |
| [`docs/`](./) | Guías de lectura, contrato HTTP, instrucciones operativas e informes de hitos. |
| [`docs/test-results/`](test-results/) | Evidencias guardadas: JUnit, OpenAPI y ejemplos JSON de ejecuciones documentadas. |

`data/` aparece si usamos el `DATA_DIR` predeterminado desde este módulo.
Contiene datos persistentes, no código; su estructura está en la
[guía](GUIA_DEL_CORE.md#9-qué-guardamos-en-sqlite-y-qué-escribimos-en-disco).
`.venv/`, `__pycache__/`, `.pytest_cache/` y `bitacora_core.egg-info/`, cuando
existen, son productos del entorno, la ejecución o la instalación del paquete.

## Archivos de entrada y configuración

Todas las rutas de las tablas siguientes parten de `core-module/`.

| Archivo | Qué hace y qué conviene reconocer |
| --- | --- |
| [`README.md`](../README.md) | Punto de entrada a las guías, ejecución y referencias del módulo. |
| [`pyproject.toml`](../pyproject.toml) | Declara Python requerido, dependencias, empaquetado de `app` y configuración de pytest. |
| [`alembic.ini`](../alembic.ini) | Configura Alembic y sus mensajes. La URL efectiva de SQLite se obtiene en `alembic/env.py` desde `Settings`. |
| [`core-module.md`](../core-module.md) | Especificación original. Los informes de hitos describen la evolución posterior; la guía sigue la implementación. |
| [`app/__init__.py`](../app/__init__.py) | Marca el paquete raíz de Python. No inicia el servidor ni aplica operaciones de dominio. |
| [`app/main.py`](../app/main.py) | `create_app` conecta configuración, motor, recursos compartidos, autenticación y routers. `app` es la instancia que importa Uvicorn. Define `/health` y el OpenAPI autenticado. |
| [`app/config.py`](../app/config.py) | `Settings` lee entorno y valores predeterminados: rutas, cuotas, umbrales, tamaños, zona horaria y embeddings. `get_settings` conserva una instancia en caché. |
| [`app/db.py`](../app/db.py) | Crea motor y sesiones; cada conexión aplica sqlite-vec, WAL y claves foráneas. `begin_write` reserva escritura. `init_db` sirve para bases nuevas de pruebas; las actualizaciones persistentes usan Alembic. |
| [`app/deps.py`](../app/deps.py) | Adapta `app.state` a dependencias FastAPI. `get_session` abre y cierra la sesión de una petición sin realizar un `commit` automático. |
| [`app/security.py`](../app/security.py) | Lee tokens y roles, autentica mediante middleware y comprueba permisos con `require_role`. |
| [`app/models.py`](../app/models.py) | Define tablas y relaciones SQLAlchemy: campos persistentes, claves foráneas, UUID, estados, logs, trabajos y artefactos. |
| [`app/mobile_dto.py`](../app/mobile_dto.py) | Define la forma pública de páginas, registros, preguntas, estados, parámetros y uso diario de la réplica, sin publicar las filas ORM completas. |
| [`app/content_versions_v1.py`](../app/content_versions_v1.py) | `payload_hash` calcula una huella estable de la pregunta. Acota una excepción de deduplicación a las versiones de contenido revisadas. |
| [`app/sync_schema_v1.py`](../app/sync_schema_v1.py) | Instala triggers y datos iniciales de sincronización. Captura cambios de entidades y relaciones en `sync_changes`, incluso si se modifican mediante SQL. Lo utilizan migraciones y bases de pruebas. |
| [`app/vector_schema_v1.py`](../app/vector_schema_v1.py) | Instala triggers que retiran entradas de los índices vectoriales cuando su contenido deja de estar vigente. |

## Routers: dónde entra cada operación

Los nombres de este apartado son archivos. La columna de operaciones contiene
ejemplos de las rutas HTTP que exponen.

| Archivo | Operaciones y siguiente paso |
| --- | --- |
| [`app/routers/courses.py`](../app/routers/courses.py) | Consulta y creación de cursos, subida de documentos, `/generation`, importación de preguntas con `/courses/{slug}/sync` y `/admin/rescan`. Llama principalmente a `ingest`, `projection` y `questions`. |
| [`app/routers/jobs.py`](../app/routers/jobs.py) | `/jobs/claim`, `heartbeat`, `release` y `result`. Define el contrato del worker; la entrega despacha a `services/results.py` y confirma contenido y finalización juntos. |
| [`app/routers/reviews.py`](../app/routers/reviews.py) | Valida lotes de `/reviews` y devuelve resultados individuales. Traduce fallos de almacenamiento o replay a HTTP. Incluye `/stats/streak`. |
| [`app/routers/planning.py`](../app/routers/planning.py) | Administra `/review-groups`, asigna cursos a grupos y publica `/questions/due`. Convierte candidatos del servicio en preguntas con opciones para HTTP. |
| [`app/routers/stats.py`](../app/routers/stats.py) | `/stats/overview`: contadores, cobertura, actividad y rachas con un esquema de respuesta explícito. |
| [`app/routers/mobile_sync.py`](../app/routers/mobile_sync.py) | `/sync/bootstrap` y `/sync/changes`: valida paginación y delega en `services/mobile_sync.read_page`. |
| [`app/routers/operations.py`](../app/routers/operations.py) | Actualización y retirada segura de cursos, CRUD de etiquetas, cobertura, generación adicional, resúmenes, cuaderno, reintento de embeddings y administración de preguntas. |
| [`app/routers/integrity.py`](../app/routers/integrity.py) | Diagnósticos y reparaciones bajo el prefijo `/admin/integrity/`: estados ausentes, archivos de preguntas y artefactos pendientes. Recupera salidas confirmadas sin repetir generación. |
| [`app/routers/judges.py`](../app/routers/judges.py) | Reversión administrativa mediante `/admin/judge-decisions/{decision_id}/revert`. Las condiciones de reactivación están en `services/judges.py`. |

## Servicios: dónde se ejecutan las reglas

### Materiales, generación y resultados

| Archivo | Responsabilidad y datos que transforma |
| --- | --- |
| [`app/services/ingest.py`](../app/services/ingest.py) | Divide Markdown y reconcilia documentos y fragmentos por hashes. `ingest_document` conserva identidades reutilizables y retira orígenes; `enqueue_generation` crea trabajos; `rescan` recorre materiales del almacén. |
| [`app/services/generation.py`](../app/services/generation.py) | `generation_payload` prepara fragmento, vecinos y enunciados que evitar. `generate_more` prioriza menor cobertura y encola hasta el número de trabajos solicitado sin duplicar los abiertos. |
| [`app/services/jobs.py`](../app/services/jobs.py) | Recupera reservas vencidas, reserva atómicamente, renueva, libera y marca resultados aceptados. La validez del contenido generado se comprueba en `results`. |
| [`app/services/results.py`](../app/services/results.py) | Despacha por `Job.type`, valida generación, comprueba duplicidad, crea preguntas con estado y encola jueces. Recibe veredictos y deriva resúmenes/cuadernos a `artifacts`. |
| [`app/services/mcq.py`](../app/services/mcq.py) | Comprueba y normaliza preguntas de opción múltiple. Rechaza opciones vacías, repetidas o iguales a la respuesta; limita distractores almacenados. Lo comparten generación, importación y consulta. |
| [`app/services/questions.py`](../app/services/questions.py) | Crea pregunta y estado juntos, comprueba procedencia y validez del estado y localiza estados ausentes. Repara solo los que faltan, sin reiniciar los existentes. |
| [`app/services/judges.py`](../app/services/judges.py) | Registra decisiones, suspende y permite revertir respetando otras causas de suspensión. Comprueba excepciones de dedup contra las huellas del contenido revisado. |

### Embeddings y similitud

| Archivo | Responsabilidad y datos que transforma |
| --- | --- |
| [`app/services/embeddings.py`](../app/services/embeddings.py) | `EmbeddingClient` llama a `/api/embed` remoto y valida la dimensión. Los fallos remotos permiten dejar contenido pendiente de vectorizar. |
| [`app/services/dedup.py`](../app/services/dedup.py) | Busca similitud dentro del curso y clasifica en aceptar, juzgar o descartar. Inserta vectores en `vec_questions` / `vec_chunks` y mantiene marcas de vectorización. |
| [`app/services/pending_embeddings.py`](../app/services/pending_embeddings.py) | `retry_questions` recorre preguntas pendientes por tandas, obtiene vectores y aplica comprobaciones de duplicidad. |

### Respuestas, planificación y estadísticas

| Archivo | Responsabilidad y datos que transforma |
| --- | --- |
| [`app/services/reviews.py`](../app/services/reviews.py) | Convierte acierto/duración en valoración, deduplica eventos por UUID, guarda logs, reconstruye estados afectados y confirma el lote. `current_streak` cuenta días que cumplen la meta. |
| [`app/services/replay.py`](../app/services/replay.py) | Reconstruye `CardState` con logs ordenados por instante y UUID y su versión de planificador. Conserva checkpoints para historiales heredados que lo requieren. |
| [`app/services/planning.py`](../app/services/planning.py) | Delimita días locales, cuenta uso, filtra candidatos y distribuye turnos por pesos. Combina presupuestos, grupos, asignaturas y urgencia de recuerdo. |
| [`app/services/stats.py`](../app/services/stats.py) | Calcula cobertura, contadores globales y por curso/grupo, actividad y rachas. La cobertura exige una pregunta estudiable asociada a un fragmento vigente. |

### Archivos y réplica

| Archivo | Responsabilidad y datos que transforma |
| --- | --- |
| [`app/services/paths.py`](../app/services/paths.py) | Valida slugs y rutas relativas y construye destinos dentro de `DATA_DIR`. Rechaza escapes y enlaces simbólicos bajo el almacén antes de leer o escribir. |
| [`app/services/projection.py`](../app/services/projection.py) | Convierte preguntas de SQLite en Markdown con frontmatter YAML. Registra publicación pendiente, la intenta tras el `commit` y permite repararla. Valida e importa ediciones manuales. |
| [`app/services/artifacts.py`](../app/services/artifacts.py) | Valida resúmenes/cuadernos del worker, comprueba versiones y revisiones y guarda `GeneratedArtifact`. Publica tras confirmar y reintenta archivos pendientes. |
| [`app/services/mobile_sync.py`](../app/services/mobile_sync.py) | Lee capturas de `sync_changes`, filtra su vista pública y pagina bootstrap/cambios. Firma y valida cursores según época y configuración; añade parámetros y uso diario. |

## Planificador: cálculo sin HTTP ni SQL

| Archivo | Qué aporta |
| --- | --- |
| [`app/scheduler/__init__.py`](../app/scheduler/__init__.py) | Marca el paquete del planificador. |
| [`app/scheduler/base.py`](../app/scheduler/base.py) | Define `CardState`, los valores de memoria que calculamos, y el protocolo `Scheduler`, con `schedule`, `retrievability` y versión. |
| [`app/scheduler/fsrs.py`](../app/scheduler/fsrs.py) | Implementa `FSRSScheduler`: estima recuerdo, actualiza dificultad/estabilidad y calcula fecha y fase del siguiente repaso. Versión: `bitacora-fsrs-5-v1`. |

`services/planning.py` decide **qué seleccionar ahora** entre varias preguntas.
`scheduler/fsrs.py` calcula **cómo queda una pregunta después de una respuesta**
y proporciona la estimación de recuerdo usada al seleccionar. Esta distinción
permite seguir ambos archivos sin confundir responsabilidades.

## Migraciones

[`alembic/env.py`](../alembic/env.py) obtiene configuración y conexión para
ejecutar las revisiones. [`alembic/script.py.mako`](../alembic/script.py.mako)
es la plantilla para nuevas revisiones, no una operación del servidor HTTP.

| Archivo | Cambio que introduce |
| --- | --- |
| [`0001_initial.py`](../alembic/versions/0001_initial.py) y [`0001_schema.sql`](../alembic/versions/0001_schema.sql) | Crean el esquema histórico inicial y tablas vectoriales. El SQL fijo evita que futuros cambios del ORM alteren lo que significa instalar 0001. |
| [`0002_question_integrity.py`](../alembic/versions/0002_question_integrity.py) | Procedencia persistente, retiradas reversibles y reparación del estado de preguntas. |
| [`0003_judge_reversal.py`](../alembic/versions/0003_judge_reversal.py) | Contexto para revertir decisiones y versión del troceado. |
| [`0004_review_replay.py`](../alembic/versions/0004_review_replay.py) | Versión del planificador en logs y checkpoints de historiales incompletos. |
| [`0005_mobile_sync.py`](../alembic/versions/0005_mobile_sync.py) | Grupos e infraestructura de réplica: capturas, metadatos y triggers. |
| [`0006_artifacts_vectors.py`](../alembic/versions/0006_artifacts_vectors.py) | Artefactos reparables y limpieza vectorial del contenido retirado. |
| [`0007_result_versions.py`](../alembic/versions/0007_result_versions.py) | Versiones de artefactos y alcance de las reversiones de duplicidad. |

Para aplicarlas sobre datos existentes, sigue [Migración y backup](MIGRACION_BACKUP.md).
La dimensión de embeddings forma parte del esquema vectorial creado; cambiar
el entorno no convierte los vectores almacenados.

## Pruebas

[`tests/conftest.py`](../tests/conftest.py) crea configuración, almacenes
temporales, aplicación y dobles de servicios para los escenarios que los usan.
[`tests/__init__.py`](../tests/__init__.py) marca el paquete. Los dobles permiten
provocar fallos o resultados concretos sin necesitar un modelo remoto. Las
pruebas HTTP y de SQLite comprueban integración y persistencia con las
herramientas que indica cada archivo.

| Archivos | Qué recorrido permiten comprobar |
| --- | --- |
| [`test_auth.py`](../tests/test_auth.py) | Autenticación y permisos de rutas. |
| [`test_chunker.py`](../tests/test_chunker.py), [`test_ingest.py`](../tests/test_ingest.py) | División Markdown, ingesta, cambios de origen e identidades. |
| [`test_jobs.py`](../tests/test_jobs.py), [`test_worker_results.py`](../tests/test_worker_results.py) | Cola, reservas, reintentos y resultados del worker. |
| [`test_mcq.py`](../tests/test_mcq.py), [`test_dedup.py`](../tests/test_dedup.py), [`test_judges.py`](../tests/test_judges.py) | Opciones, similitud, decisiones y reversiones. |
| [`test_reviews.py`](../tests/test_reviews.py), [`test_review_wire_edges.py`](../tests/test_review_wire_edges.py), [`test_review_atomicity.py`](../tests/test_review_atomicity.py) | Contrato de envío, UUID, validaciones y confirmación o rollback del lote. |
| [`test_replay_contract.py`](../tests/test_replay_contract.py), [`test_version_migration.py`](../tests/test_version_migration.py) | Reconstrucción ordenada, estados históricos y versiones. |
| [`test_daily_plan.py`](../tests/test_daily_plan.py), [`test_planning_fairness_regression.py`](../tests/test_planning_fairness_regression.py) | Cuotas, días locales, selección y reparto por pesos. |
| [`test_stats_overview.py`](../tests/test_stats_overview.py) | Contadores, cobertura y actividad publicada. |
| [`test_mobile_sync.py`](../tests/test_mobile_sync.py) | Bootstrap, cambios, bajas, cursores y vista pública. |
| [`test_projection.py`](../tests/test_projection.py), [`test_artifacts.py`](../tests/test_artifacts.py) | Proyección, importación de cambios, resúmenes y cuadernos. |
| [`test_integrity.py`](../tests/test_integrity.py), [`test_final_integrity_edges.py`](../tests/test_final_integrity_edges.py) | Diagnóstico, reparación y condiciones de integridad. |
| [`test_migrations.py`](../tests/test_migrations.py), [`test_migration_matrix.py`](../tests/test_migration_matrix.py) | Instalación y actualización desde esquemas anteriores, incluidos vectores. |
| [`test_core_operations.py`](../tests/test_core_operations.py) | Administración, cobertura, generación adicional y artefactos. |
| [`test_core_e2e.py`](../tests/test_core_e2e.py) | Recorridos completos y concurrencia. |
| [`test_final_regressions.py`](../tests/test_final_regressions.py), [`test_f5_regressions.py`](../tests/test_f5_regressions.py) | Regresiones de finalización y situaciones límite entre subsistemas. |

Los fixtures [`schema_0001.sql`](../tests/fixtures/schema_0001.sql),
[`fsrs_v1.json`](../tests/fixtures/fsrs_v1.json) y
[`planning_v1.json`](../tests/fixtures/planning_v1.json) conservan el esquema
antiguo y casos de referencia de los cálculos.
[`docs/test-requirements.txt`](test-requirements.txt) registra las dependencias
fijadas para las ejecuciones documentadas.

Desde `core-module/`, podemos seguir un recorrido con sus pruebas:

```sh
python -m pytest -q tests/test_reviews.py tests/test_replay_contract.py tests/test_review_atomicity.py
python -m pytest -q tests/test_ingest.py tests/test_jobs.py tests/test_worker_results.py
python -m pytest -q tests/test_mobile_sync.py tests/test_daily_plan.py
```

Son instrucciones para ejecutar las comprobaciones en el entorno preparado.
Los resultados anteriores se conservan en los informes y en `docs/test-results/`.

## Dónde ampliar una explicación

| Necesidad | Documento |
| --- | --- |
| Seguir ejecución y cambios de estado | [Guía del Core](GUIA_DEL_CORE.md). |
| Consultar JSON, cursores y confirmación de respuestas | [API móvil v1](CORE_MOBILE_API.md). |
| Ver peticiones y respuestas guardadas | [Ejemplos JSON](test-results/mobile-api-examples.json) y [OpenAPI](test-results/core-openapi.json). |
| Actualizar o restaurar | [Migración y backup](MIGRACION_BACKUP.md). |
| Consultar decisiones y verificaciones por etapa | [Finalización F0–F6](FINALIZACION_CORE.md), [C0–C1](C0-C1.md) y [C2](C2.md). |
