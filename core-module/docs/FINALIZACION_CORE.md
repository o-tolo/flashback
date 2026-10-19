# Finalización de Bitácora Core

Especificación vinculante: `../../Prompt-Codex-finalizar-Bitacora-Core.md`.
Trabajo directo sobre el repositorio. No se modifica ninguna base de usuario.
Se conservan los cambios previos de la raíz (`core-module.zip` eliminado y
la especificación final sin registrar).

## F0 — Baseline y auditoría

Entorno: Python 3.12.3, venv `/tmp/bitacora-final-venv`, dependencias exactas de
`docs/test-requirements.txt`. Instalación con `pip install -r
docs/test-requirements.txt -e '.[dev]'`. El primer intento sin red falló por DNS;
el segundo, autorizado por el entorno, terminó con código 0.

Comando baseline desde `core-module/`:

```sh
/tmp/bitacora-final-venv/bin/python -m pytest -q --ignore=tests/test_final_regressions.py --tb=short --junitxml=docs/test-results/f0-baseline.xml
```

Resultado: **153 passed, 162 warnings, 6.92 s, exit 0**. C0–C2 comprobados.
TestClient se bloquea dentro del sandbox: el intento limitado a 55 segundos
terminó con **124**, sin resultado de suite. Las pruebas HTTP posteriores se
ejecutan fuera del sandbox con autorización. No hay ejecuciones canceladas con 130.

Regresiones previas a las correcciones:

```sh
/tmp/bitacora-final-venv/bin/python -m pytest -q tests/test_final_regressions.py --tb=short --junitxml=docs/test-results/f0-regressions-before.xml
```

**4 failed, exit 1**, por los motivos esperados: `0001` crea columnas posteriores;
UUID repetido en lote causa `IntegrityError`; entrega inversa cambia FSRS y hace
regresar `last_review`; UUID contradictorio se acepta como duplicado.

La revisión `0001` pasa a usar una captura SQL literal del esquema original,
idéntica al fixture histórico. Se mantienen sus identificadores y vec0. `0002`
realiza el backfill mediante SQL histórico, sin consultar modelos futuros.
Las modificaciones funcionales siguientes tendrán revisiones nuevas.

Verificación F0: `pytest -q tests/test_migrations.py tests/test_migration_matrix.py
tests/test_final_regressions.py::test_initial_revision_is_historical_not_current_orm
--tb=short --junitxml=docs/test-results/f0-migrations.xml`: **7 passed, 21 warnings,
0.54 s, exit 0**. Instalación vacía y actualizaciones desde 0001/0002/0003,
repetición de upgrade, backups SQLite abiertos y comparados, UUID, relaciones,
chunks, estados, logs y ambos índices vec0 preservados; WAL y foreign keys válidos.

Inventario efectivo inicial: `docs/test-results/f0-openapi.json`, generado desde
OpenAPI. Incluye los DTO de worker, cursos/documentos/generación, revisiones,
racha y administración de integridad y jueces. Faltaban due, overview y réplica.

**F0 terminado.** Las tres regresiones restantes se resuelven en F1.

## F1 — Revisiones y replay

`POST /reviews` valida UUID, booleano/entero estrictos, duración 0–86 400 000 ms,
lotes de 1–500 elementos e instantes con zona entre 2000-01-01 y ahora + 5 minutos.
Los instantes se normalizan a UTC; SQLite conserva UTC sin offset por compatibilidad.

`BEGIN IMMEDIATE` serializa el lote antes de consultar UUID o estados. Cada UUID
aceptado se hace visible al siguiente elemento mediante flush; el commit incluye
todos los logs y estados. Rechazos semánticos parciales se identifican por entrada:
`applied`, `duplicate`, `unknown_question`, `conflict`. `acknowledged=true` permite
retirar la entrada de la outbox; conflictos requieren intervención y no se retiran.
`unknown_question` es definitivo: no se inventa material borrado. Error de esquema
422 no aplica el lote; almacenamiento/bloqueo devuelve 503, `retryable=true`, sin
confirmar ninguna entrada. Ante pérdida de la respuesta se reenvía todo el lote.

Se reconstruye solo cada pregunta afectada, por `(reviewed_at UTC, id)` usando el
rating guardado. Un UUID contradictorio nunca se sobrescribe. Las preguntas
suspendidas admiten reseñas mientras exista su estado, sin reactivarlas.

Migración **0004**: `review_logs.scheduler_version` y `review_replay_bases`.
Versión interna **bitacora-fsrs-5-v1**, pesos y fórmulas originales sin cambios.
Los cambios futuros deben introducir versión y evaluador histórico explícitos;
no se reinterpretan ratings con umbrales nuevos ni se recalculan masivamente
estados al arrancar. La versión v1 queda caracterizada mediante fixtures.

Compatibilidad conservadora: si el estado heredado no coincide con replay
cronológico ni con el antiguo orden de recepción, se conserva un checkpoint al
recibir la siguiente reseña. Se mantienen estado y logs originales. Solo se
aceptan instantes posteriores al checkpoint; los anteriores/iguales devuelven
`conflict`, `reason=legacy_before_checkpoint`. Esto evita inventar historial o
reiniciar progreso importado/incompleto. El downgrade de 0004 se rechaza si hay
checkpoints: se restaura el backup completo con el código anterior.

Primera verificación F1: regresiones, reviews históricas y migraciones:
**18 passed, 23 warnings, 1.00 s, exit 0**, JUnit `f1-first.xml`.
Verificación completa F1:

```sh
/tmp/bitacora-final-venv/bin/python -m pytest -q --tb=short --junitxml=docs/test-results/f1-full.xml
```

**276 passed, 176 warnings, 16.44 s, exit 0**. Incluye ocho conexiones SQLite
concurrentes, reenvío tras reinicio, UTC/DST, empates UUID, ratings persistidos,
suspensión, validaciones, checkpoints y 25 transiciones FSRS numéricas.
`f1-atomicity.xml`: **2 passed, exit 0**, bloqueo real y fallo de commit inyectado.
**F1 terminado.**

## F2 — Réplica incremental

Decisión: snapshots históricos completos en `sync_changes`, capturados por
triggers SQLite, con secuencia `AUTOINCREMENT`. Así se cubren escrituras ORM,
SQL directo, asociaciones `secondary`, cascadas y todos los commits internos
de ingest/rescan. Snapshot y cambio se confirman o revierten juntos. No hay
watchers, jobs, brokers ni reconstrucción por timestamps.

Migración **0005**: `sync_meta`, `sync_changes`, triggers e índice compuesto.
Incluye únicamente el fundamento de grupos necesario para exportarlos en F2:
`review_groups`, General id=1 y un grupo por curso; CRUD/planificación quedan en F3.
La columna de grupo se añade nullable por la restricción SQLite de ADD REFERENCES;
se rellena General y triggers impiden nulos posteriormente. IDs de grupos no se
reutilizan. No se modifica ningún estado, log, chunk ni vector existente.

`GET /sync/bootstrap` fija watermark al empezar y pagina las últimas versiones
de cada entidad anteriores a ese watermark. Ediciones y borrados posteriores
no cambian esas páginas. Al terminar entrega `changes_cursor` desde watermark.
`GET /sync/changes` entrega snapshots/tombstones por secuencia total. Cada petición
usa BEGIN explícito para fijar un snapshot SQLite real. Reintentar un registro
es idempotente aplicando su `revision` por `(entity,id)`, incluso tras borrados.

Cursores opacos firmados con secreto por BD; validan protocolo, época, parámetros,
tipo de descarga y límites. 400 identifica cursor inválido; 410 exige bootstrap
por cambio incompatible/parámetros. Ambos incluyen `bootstrap_required=true`.
v1 conserva el feed completo: no hay caducidad temporal ni compactación que
pueda perder un móvil desconectado. Su crecimiento es una limitación operativa
explícita, sin añadir un servicio de mantenimiento.

Roles review/admin. Solo cursos con tags/grupo, grupos y MCQ activas válidas con
payload completo/estado; suspensión o invalidación se exporta como tombstone.
No se exponen documentos internos, paths, vectores, jobs, tokens ni secretos.
Respuesta incluye versión, parámetros y timestamps UTC. Límite 1–500 registros.

Migraciones/regresiones tras 0005: **10 passed, 23 warnings, 0.74 s, exit 0**,
`f2-migrations.xml`. Cliente simulado: **43 passed, 3.07 s, exit 0**; incluye
comparación contra tablas canónicas (sin usar el feed para construir el esperado),
interrupciones/reintentos, cambios entre páginas, todas las entradas escritoras,
cascadas y rollback, respuestas offline, roles, límites y cursores incompatibles.
Los floats serializados por SQLite JSON se comparan con tolerancia estricta por
su representación decimal; los estados SQLite originales no se alteran.

La revisión automática rechazó refrescar el índice MCP por posible exportación
del repositorio. Se mantiene el índice existente y se leen localmente los archivos
nuevos; no bloquea el trabajo ni se intenta eludir ese rechazo.

Suite F2 completa: **319 passed, 188 warnings, 20.11 s, exit 0**,
`f2-full.xml`. **F2 terminado.**

## F3 — Grupos y plan diario

General se asigna mediante 0005 a cursos existentes y nuevos. Los grupos tienen
ID estable, nombre único, peso positivo finito, habilitación y timestamps.
CRUD `/review-groups` y asignación `PUT /courses/{slug}/review-group`: escritura
admin y lectura review/admin. General no se borra; borrar otro grupo vinculado
exige destino explícito y reasigna todos sus cursos en la misma transacción.
Tags no cambian de función.

`GET /questions/due` usa el dominio `build_daily_plan`, sin lógica FSRS duplicada.
Presupuesto global `DAILY_QUESTION_BUDGET=50`: número de presentaciones contestadas
(reseñas aceptadas) en el día local, no minutos ni descargas. Máximo de nuevas
`NEW_QUESTIONS_PER_DAY=20`: preguntas cuyo primer log histórico cae en ese día.
Una respuesta repetida de una pregunta no consume otra nueva; UUID duplicados
no consumen ningún cupo. Se aceptan todas las respuestas offline válidas aunque
la suma supere el presupuesto: nunca se descarta historial por una cuota.

Primero vencidas, después nuevas. Se excluyen suspendidas, MCQ inválidas, estados
ausentes/inválidos y due futuro. Urgencia dentro del grupo: menor R del mismo
Scheduler (`retrievability(stability, elapsed_days)`), después due/curso/UUID.
Sin last_review se usa elapsed=0; estabilidad no positiva usa el R=0 original.
Para intercalar asignaturas se evita repetir la anterior del grupo cuando haya
otra disponible; entre esas alternativas manda R. No se añade prioridad mutable.

Reparto **weighted-finish-v1**: cada grupo g genera eventos k/peso(g), k=1,2,...;
se ordenan por ese cociente racional y después ID. Cada posición diaria consulta
el evento `fecha.toordinal() + reseñas_hoy + posición`. Se salta el
prefijo en O(G²), sin simular los días previos ni persistir otra planificación.
Los pesos se interpretan como racionales de su representación decimal. En cada
paso participan solo grupos con candidatos: el cupo no usado se redistribuye.
El desplazamiento diario de una posición evita huecos permanentes cuando el cupo
de nuevas es menor que el presupuesto global. No hay redondeo diario a cero:
un peso positivo siempre genera eventos; con 99:1
y presupuesto 1 aparece el grupo pequeño una vez por cada 100 días completos.
Dos fases vencidas/nuevas conservan la prioridad temporal global.

Modo auto excluye grupos deshabilitados. Modo manual exige slugs o grupos
explícitos y permite los deshabilitados; conserva presupuesto y límite de nuevas.
Filtros desconocidos 404, parámetros/modo manual sin filtro 422. La descarga
online baraja exactamente una correcta y DISTRACTORS_SHOWN distractores únicos;
sus IDs solo son estables dentro del snapshot.

Extensión aditiva del DTO de réplica: `daily_usage` informa fecha local, reseñas,
nuevas y presupuestos restantes en cada página. Permite seleccionar localmente
sin inferir contadores a partir de un catálogo parcial. Se usa el valor de la
última reconciliación; los pendientes locales se suman provisionalmente. En
bootstrap refleja la fecha de la petición, no el watermark de contenido; la
activación final exige alcanzar deltas. No invalida el cursor al cambiar el día.
Varias copias offline pueden exceder cuotas antes de sincronizar; el Core informa
el resultado canónico y conserva todas las reseñas aceptadas.

Compatibilidad inicial F3: **50 passed, 26 warnings, 3.49 s, exit 0**,
`f3-compatibility.xml`. Pruebas de aceptación y fixtures de selección en curso.

Regresión adicional antes de corregir: **1 failed, exit 1**, `f3-fairness-before.xml`.
Multiplicar el ordinal por presupuesto omitía todos los turnos del grupo pequeño
con pesos 99:1, presupuesto 50 y nuevas 20. El desplazamiento unitario corrige el
problema sin estado persistente adicional; en 100 días se esperan 1980:20 selecciones.

Aceptación F3: **72 passed, 4.07 s, exit 0** y regresión adicional **1 passed,
0.38 s, exit 0**. Fixtures `tests/fixtures/planning_v1.json` (13 vectores) y
pruebas HTTP/domain cubren pesos, redistribución, cuotas, R, intercalado, MCQ,
UTC/DST, filtros, modo manual, roles y snapshot de lectura con commit concurrente.
Suite completa: **392 passed, 188 warnings, 26.23 s, exit 0**, `f3-full.xml`.
**F3 terminado.**

## F4 — Estadísticas y cierre del repaso

`GET /stats/overview`: snapshot de lectura SQLite único; métricas globales,
por curso y por grupo actual, cobertura y contadores diarios. `active`, `suspended`
y `stale` cuentan status, incluso material antiguo inválido; `reviewable` exige
MCQ válida/estado válido y status active. `new` son repasables nunca contestadas;
`due` son repasables programadas con due <= ahora, sin aplicar cuotas ni excluir
grupos deshabilitados (su backlog no desaparece). Los estados FSRS contados son
los de preguntas repasables. Las reseñas se atribuyen al curso/grupo actual,
no se inventa una asignación histórica que nunca se guardó en ReviewLog.

Cobertura: chunks vigentes de documentos no desaparecidos; cubierto si tiene al
menos una MCQ activa válida con estado válido. Las preguntas manuales sin chunk
no cubren arbitrariamente un fragmento. Ratio 0 si no hay fragmentos. La función
de dominio se reutilizará en F5 para el endpoint y generación bajo demanda.

`GET /stats/streak`: meta `DAILY_REVIEW_GOAL=20` reseñas aceptadas por día local.
Racha de días que alcanzan esa meta; hoy incompleto conserva la racha de ayer.
`active_days_streak` conserva por separado la semántica de días con >=1 reseña.
Incluye goal, today_reviews, goal_met_today, fecha local y timestamp de cálculo.
No se suman elapsed_ms para inventar duración de sesión.

La prueba histórica de calendario fija meta=1 explícitamente; la nueva prueba
verifica el defecto=20 y que 19 respuestas no completan el día. Los endpoints
mantienen rol review/admin y DTO tipados en OpenAPI. Pruebas nuevas de HTTP,
offline desordenado/idempotente, cobertura, grupos, medianoche y ambos DST:
**24 passed, 1 warning, 1.19 s, exit 0**, `f4-focused.xml` (incluye reviews previas).
Suite completa F4: **408 passed, 188 warnings, 27.81 s, exit 0**,
`f4-full.xml`. **F4 terminado.**

## F5 — Operación y robustez

Regresiones previas: `pytest -q tests/test_f5_regressions.py --tb=short
--junitxml=docs/test-results/f5-before.xml`: seis fallos reproducidos, exit 1:
sync no puede subir; slug y filename escapan su ubicación; IDs de documento
repetidos duplican jobs; resultados estáticos no escriben Markdown; KNN global
oculta duplicados de la misma asignatura tras 21 vecinos de otros cursos.
Implementación y aceptación completadas con la evidencia siguiente.

Correcciones F5:

- Rutas centralizadas: slugs/rutas relativas, UTF-8 y tamaño de subida; sin
  traversal, drives Windows, enlaces simbólicos ni salida de DATA_DIR. La propia
  BD y devices.conf tampoco pueden redirigirse mediante symlink. DATA_DIR puede
  ser relativo o moverse; solo se persisten rutas relativas de contenido.
- Subida habilitada a sync/admin; la escritura Markdown usa temporal/rename y
  bloqueo SQLite antes de actualizar el índice. Si falla después el commit,
  el Markdown sigue siendo fuente de verdad y rescan manual repara el índice.
  Rescan también importa cambios de nombre/descripción de course.yaml, conserva
  metadatos si falta ese archivo y no lee fuentes externas. No hay escaneo al inicio.
- Generación inicial desduplica IDs y serializa comprobación/encolado; conserva
  content, heading_path, language y añade avoid y background_before/background_after.
  AVOID reúne preguntas recientes del documento y similares del mismo curso si
  ya hay vectores. No llama a inferencia al encolar. `generate-more?n=K` crea hasta
  K trabajos de fragmentos, primero menor cobertura, omitiendo pendientes/reclamados.
  No promete K preguntas aceptadas: el worker y dedup determinan ese resultado.
- `GET /courses/{slug}/coverage`, CRUD restante de cursos/etiquetas y administración
  de suspensión/restauración. Restaurar exige fuente vigente/MCQ válida y no elude
  juicios negativos sin revertir. Editar estado no reinicia FSRS. Borrado de pregunta
  solo sin reseñas/progreso/decisiones; material con historial se suspende. Borrar
  curso solo vacío y sin archivos sin indexar; su carpeta se archiva dentro de
  DATA_DIR para no perder metadatos y evitar que rescan lo cree otra vez.
- La dedup busca dentro del curso antes de limitar vecinos e ignora MCQ inválidas;
  no pierde candidatos tras vecinos de otros cursos. Un reintento diferido por
  lotes vectoriza preguntas pendientes y aplica las mismas bandas, preservando
  logs/FSRS si una duplicada se suspende. Se ejecuta al recibir generación válida
  y mediante POST /admin/embeddings/retry. HTTP caído/malformado deja pendientes.
- Migración **0006**: generated_artifacts y triggers de limpieza vec0 al suspender
  o borrar preguntas/chunks. Solo retira vectores no vigentes; los válidos y el
  historial se conservan. Restaurar deja embedding pendiente, sin bloquear repaso.
- Summary/scratchpad guardan contenido confirmado y dirty/error persistentes;
  publicación después de commit, temporal/fsync/rename, reparación explícita tras
  reinicio. Resultado worker `{markdown}` o `{text}`, nunca paths arbitrarios.
  Rutas `output/summaries/<document_id>/summary.md` y `output/scratchpad/course.md`.
  Tipos de artefacto internos summary/scratchpad. Encolado manual de ambos tipos.

Dos fixtures históricos de cola usaban summarize_document sin curso/documento;
se completaron sus fuentes y el primer resultado válido para seguir comprobando
lease tardío y already_done. No cambian sus endpoints ni la aceptación tardía.
El fixture de bandas ahora contiene una MCQ válida; la política de dedup ya no
debe descartar preguntas nuevas por material antiguo imposible de repasar.

Verificación F5: **109 passed, 73 warnings, 5.44 s, exit 0**, `f5-integrity.xml`
(regresiones, artefactos, worker y migraciones); **77 passed, 43 warnings, 6.65 s,
exit 0**, `f5-compatibility.xml` (C1/C2 y réplica). Operación adicional: primera
ejecución 26 passed/2 failed por dos errores en fixtures nuevos (vector válido
marcado como inválido e instancia ORM expirada tras borrarla); corregidos sin
alterar producción. Resultado **28 passed, 7 warnings, 1.90 s, exit 0**,
`f5-operations-final.xml`. La suite completa y la revisión se detallan debajo.

La primera suite F5 terminó **524 passed, 194 warnings, 35.40 s, exit 0**. La
revisión independiente detectó después tres defectos adicionales: scratchpad
antiguo sobrescribe fuentes nuevas; retry deshace una reversión dedup; borrar el
peer de judge_dedup deja una FK inválida. `f5-review-before.xml`: **3 failed,
exit 1**, reproduciendo los tres antes de corregir.

Se añade **0007**: revision/last_job_id de artefactos y hashes de contenido en
decisiones. Scratchpad encola base_revision/source_versions; resumen encola
base_revision y hash Markdown. Conflicto de fuente/base o resultado anterior a
otro confirmado: 409 y job invalidado, sin sobrescribir archivo/BD. Se conserva
aceptación de lease tardío cuando el snapshot aún es válido. Artefactos 0006 sin
productor conocido se preservan y requieren nuevo encolado antes de reemplazarse.

La reversión dedup protege esa pareja en ambas orientaciones y solo con los dos
payloads aprobados. Cambiar contenido levanta la exención. Reversiones antiguas
se anclan conservadoramente al contenido actual mediante 0007; no se inventa el
payload anterior. Borrado invalida jobs por question_id y related_question_id y
protege decisiones en ambas relaciones. Un peer desaparecido también se valida
al recibir resultados; los juicios antiguos sin peer explícito siguen admitidos.

Verificación focal tras correcciones: **138 passed, 67 warnings, 8.28 s, exit 0**,
`f5-review-final.xml`. El intento anterior detectó además una edición en un assert
equivocado y un chequeo demasiado estricto de peer nullable; ambos se corrigieron.
La migración 0006→head con contenido/artefactos/reversiones reales también se prueba
en `test_version_migration.py`; todos los UUID, estados y contenido permanecen.

Prueba de cambio de contenido: **5 passed, exit 0**, `f5-content-versions.xml`.
Suite completa F5 después de todas las correcciones: **530 passed, 196 warnings,
36.72 s, exit 0**, `f5-full-final.xml`. La segunda revisión independiente no
encontró defectos reproducibles pendientes en los tres fixes; su ejecución propia
se interrumpió y no se cuenta como prueba. **F5 terminado.**

## F6 — Verificación integrada y entrega

`test_core_e2e.py` enlaza curso → Markdown/chunks → confirmación de generación →
claim/result → MCQ/estado → bootstrap paginado → reseñas offline inversas y
duplicadas → replay → deltas → grupos/plan → overview/racha. Comprueba edición
parcial conservando chunk y progreso, suspensión/restauración, juez/reversión,
embeddings apagados y su recuperación, sin LLM ni Internet. Se repite con fallo
de conexión, timeout y HTTP 500 del adaptador remoto real simulado en su frontera
HTTP. Verifica logs canónicos y compara la réplica de diccionarios con las tablas.

El mismo flujo copia DATA_DIR a un directorio nuevo mediante SQLite backup API,
renueva época/secreto, abre otro Core y comprueba bootstrap, reenvío idempotente,
proyecciones, estados, ambos vec0, foreign_key_check, integrity_check y WAL.
Ocho workers concurrentes reclaman ocho jobs una sola vez; ocho llamadas adicionales
no reciben trabajo. Los fallos de commit/proyección y la reparación tras reinicio
también permanecen en la batería de etapas anteriores.

Primer intento E2E: **3 failed, 2 passed, exit 1**, `f6-e2e-first.xml`, por un error
del nuevo test al pasar rating textual directamente al Scheduler numérico.
Corregido solo el test: **5 passed, 76 warnings, 1.88 s, exit 0**,
`f6-e2e-second.xml`.

Dos límites adicionales del contrato F1 se reprodujeron en F6 antes de corregir:
Pydantic interpretaba Unix timestamps sin zona explícita y una entrada unknown
permitía reutilizar el UUID con otro contenido más tarde en ese lote.
`f6-review-edges-before.xml`: **4 failed, exit 1**. Ahora JSON exige fecha ISO
explícita con zona y se compara el contenido de UUID rechazados dentro del lote.
Se conservan las comparaciones contra logs ya aceptados y la semántica de rechazos.
Verificación focal de límites, replay y E2E: **123 passed, 76 warnings, 6.53 s,
exit 0**, `f6-focused.xml`.

OpenAPI declara X-Device-Token, respuestas 401/403 y la excepción pública health;
mantiene DTO de réplica, revisiones, plan y estadísticas. El test consulta la ruta
autenticada y guarda `test-results/core-openapi.json`. El E2E genera JSON real en
`test-results/mobile-api-examples.json`; nunca incluye tokens ni secretos/rutas
del servidor. README y la guía de backup describen el procedimiento operativo.

Entorno final: Python **3.12.3**, SQLite **3.45.1**, sqlite-vec **0.1.9**, FastAPI
**0.143.3**, SQLAlchemy **2.1.5**, pytest **9.1.1**. Dependencias exactas en
`test-requirements.txt`. `python -m pip check`: **exit 0**, sin requisitos rotos
(aviso de caché pip no escribible, sin efecto en el resultado).

Comando final desde `core-module/`, sin filtros ni exclusiones:

```sh
/tmp/bitacora-final-venv/bin/python -m pytest -q --tb=short --junitxml=docs/test-results/f6-full.xml
```

Resultado real: **539 passed, 271 warnings, 38.84 s, código de salida 0**.
[JUnit original](test-results/f6-full.xml), generado por pytest y sin edición.
Los avisos corresponden a deprecaciones de TestClient/httpx, adaptador datetime
de sqlite3 y configuración path_separator de Alembic; no hay pruebas fallidas,
omitidas ni canceladas. Las ejecuciones fallidas previas se conservan como evidencia
del diagnóstico, sin reemplazar sus resultados por cifras de otra ejecución.
`git diff --check` desde la raíz: **código 0**, sin salida.

**F6 terminado. Core preparado para empezar la PWA.** La autoridad persistente
sigue siendo el FSRS propio; el worker conserva sus rutas, leases y aceptación de
resultados tardíos válidos. C0–C2 permanecen cubiertos por la suite completa. No
se conocen fallos reproducibles pendientes de corrupción o pérdida de historial
en los recorridos verificados. Esta conclusión corresponde al entorno indicado
y a workers/embeddings simulados; no presupone una GPU ni un móvil ya desplegados.

Resumen de migraciones: 0001 representa el esquema histórico mediante SQL
congelado, sin importar el ORM actual; 0002 usa SQL histórico para el backfill.
Los IDs aplicados no cambian. **0004** añade versión/replay, **0005** grupos y feed,
**0006** artefactos/limpieza vectorial y **0007** versiones de resultados/reversiones.
Antes de actualizar datos reales, seguir [backup y restauración](MIGRACION_BACKUP.md).
Los guardas de downgrade rechazan perder datos nuevos; la vuelta atrás segura usa
backup completo y código compatible. No se ha migrado ni modificado DATA_DIR del usuario.

La selección offline del MVP usa el catálogo descargado y excluye respuestas
pendientes hasta reconciliar. Durante desconexión, varios dispositivos pueden
exceder provisionalmente cupos; el Core incorpora todas las reseñas válidas y
publica contadores canónicos. La planificación dinámica exacta de varios días
offline, PWA, recuerdo asistido/flashcards y FSRS en TypeScript quedan aplazados
expresamente por alcance. Tampoco se añade compactación al feed v1: crece con las
escrituras, conservando snapshots y cursores históricos. Una futura retención
necesitará un corte explícito y recuperación mediante bootstrap.

La meta activa es un número de reseñas, no duración de sesión. SESSION_GOAL_MINUTES
se conserva como configuración histórica sin convertir elapsed_ms en minutos de
actividad. Los checkpoints heredados preservan estados no reconstruibles y sus
conflictos se muestran a la outbox según el contrato documentado.

| Estado | Entrega / alcance |
| --- | --- |
| terminado | F0–F6: baseline C0–C2; migraciones/backup; reseñas cronológicas e idempotentes; réplica paginada; grupos/plan; estadísticas/racha; generación, CRUD y proyecciones reparables; E2E y 539 pruebas completas. |
| pendiente no bloqueante | PWA y worker GPU desplegado, por separado; recuerdo asistido, FSRS local/replanificación exacta de varios días offline y compactación del feed, ampliaciones fuera de este encargo. Avisos de deprecación de dependencias documentados. |
| bloqueante | Ninguno conocido para iniciar el MVP móvil con el contrato v1 documentado. |
