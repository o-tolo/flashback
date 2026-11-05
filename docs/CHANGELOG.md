# Registro de cambios

Una entrada por hito ejecutado (las nuevas arriba). Cada entrada lista las
decisiones tomadas, los elementos *Propuesto* convertidos en *Decidido* por la
ejecución y las dependencias nuevas con su justificación.

## H5 — Extractores, Fuentes y unidades (2026-11-05)

**Hecho**
- Tablas `sources` y `source_units` (migración `0005`), carpeta inmutable `courses/<slug>/sources/<id>/{original.<ext>,extracted.md}`, FTS5 (`fts_units`) y vectores (`vec_units`, diferibles) solo para Fuentes de referencia.
- Interfaz `Extractor` (C5) con `markdown_text` (md/txt, UTF-8/BOM/latin-1 con aviso) y `pdf` (pdfplumber): quita cabeceras y pies repetidos, une palabras partidas y párrafos entre páginas, detecta encabezados y tablas y **rechaza** el PDF sin capa de texto (`no_text_layer`).
- Unidades estructurales de 150–1 500 tokens sin partir `$$`, código ni tablas; la unión de las unidades recompone el texto (prueba de propiedad). Fuentes duplicadas por hash se detectan y se reutilizan.
- API `/courses/{slug}/sources`, `/sources/{id}` (C6) y pantalla «Fuentes» en la UI (varios archivos, rol base/referencia, avisos, rechazo con motivo, unidades, borrado).
- Spike S2 cerrado con PDF **sintéticos** (`docs/SPIKE-S2.md`): `pdfplumber` 6/6 con la limpieza frente a `pymupdf4llm` 2/6 (y licencia AGPL).
- Pruebas: Core 333 (+9), Worker 8.

**Pendiente de confirmar por el usuario**
- El criterio de aceptación del plan pide ≥ 3 PDF reales suyos; no los tengo. La elección de biblioteca (S2) se hizo con PDF sintéticos y debe repetirse con PDF reales.

**Decisiones tomadas (Propuesto → a confirmar)**
- Un PDF rechazado se guarda como Fuente (`extract_status=rejected`, original conservado) sin unidades, para que el usuario vea el motivo.
- El borrado de Fuentes tiene un gancho `source_in_use` (siempre falso hasta H6).

**Dependencias nuevas:** `pdfplumber` (MIT; extracción de PDF con capa de texto) y `reportlab` solo de desarrollo (PDF sintéticos en las pruebas).

## H4 — App Android autónoma (2026-11-05)

**Hecho**
- Core: `POST /flags` idempotente por UUID de cliente (`question_flags`, migración `0004`): la pregunta marcada pasa a `flagged` (tombstone en la réplica) y una segunda marca tras un rechazo la retira; `scheduler_version` opcional en `/sync/*` y `parameters.offline_rescheduling` verdadero solo si coincide con el del Core (el cursor no depende de ello); `payload_version` en el payload de pregunta.
- App: FSRS en Kotlin (`domain/Fsrs.kt`, port literal del Python, versión `flashback-fsrs-5-v1`); estado provisional (`provisional_state`) que ordena la sesión sin Core y se descarta al reconciliar; contadores y racha locales; «Marcar para revisión» (`pending_flags` + outbox, oculta la pregunta al instante); HTTP en claro permitido con aviso fuera de loopback/RFC 1918/`100.64.0.0/10`/`.local`; Room v2 con migración 1→2 no destructiva; sin administración en la app.
- Pruebas de aceptación: A1 (30 días sin Core), A2 (reconciliación contra un Core real: `RealCoreTest`, con `app/scripts/seed-core.py` y `app/scripts/test-real-core.sh`; se activa con `CORE_TEST_PYTHON`, si no se salta), A3 (vectores de oro de FSRS Python↔Kotlin), A4 (versión distinta ⇒ no replanifica), A5 (marca persistente) y una de migración. `./gradlew test lintDebug assembleDebug` pasa; Core 324, Worker 8.
- A2 destapó un fallo real del Core: H2 había retirado el campo `stale` de `/stats/overview`, que la app v1 exige; se restituye como campo obsoleto fijo a 0 (el contrato solo admite cambios aditivos) con una prueba.

**Decisiones tomadas (Propuesto → a confirmar)**
- `offline_rescheduling` lo decide el Core según el `scheduler_version` que anuncia la app en cada petición de sync.
- La respuesta de `POST /flags` es `{id, status: recorded|duplicate|unknown_question|conflict, acknowledged, question_status}`; el agrupado en lotes y `verify_flagged` quedan para H7.
- La app no instala en dispositivo/emulador en esta sesión (solo pruebas JVM, Lint y compilación de APK debug); no se hizo prueba instrumentada.

**Dependencias nuevas:** ninguna.

## H3 — Interfaz web del Core v1 (2026-11-04)

**Hecho**
- UI en el propio Core (`core/flashback_core/ui/`): FastAPI + Jinja2 + HTMX, sin Node ni CDN (HTMX 2.0.4 y KaTeX 0.16.11 servidos desde `/ui/static`).
- Login (`/ui/login`) con el token de administración en cookie `HttpOnly` + `SameSite=Strict` (`Secure` con `UI_COOKIE_SECURE`, caducidad `UI_SESSION_HOURS`); CSRF en formularios; toda ruta `/ui` sin cookie redirige al acceso. `security.py` exime `/ui` del `X-Device-Token`.
- Pantallas 1 (asignaturas, diario del Worker en solo lectura, subida mínima de `.md`/`.txt`), 4 (documentos, lint, fragmentos, reingesta), 5 (generación por documento/sección/fragmento, con confirmación extra si el lint es `error` y `LINT_ERRORS_BLOCK_GENERATION`), 6 (cola y compuerta, progreso, ETA por mediana histórica, estado del Worker, parada, reintentos, notificación del navegador) y 7 (preguntas solo lectura con filtros y detalle: fragmento, ejecución y verificaciones; LaTeX con KaTeX local).
- `docs/UI.md`: nota sobre HTMX, autenticación y mapa de rutas.
- Revisión manual con navegador real (Chromium + Playwright, capturas fuera del repo) en escritorio y móvil.
- Pruebas: Core 321 (una de humo de la UI, según la política del plan), Worker 8.

**Decisiones tomadas (Propuesto → a confirmar)**
- «Archivar» asignatura = eliminar solo si está vacía (se archiva su carpeta); no existe un estado archivado en el modelo de datos.
- El token de la cookie es el propio token admin (como dice el plan), no una sesión derivada.
- La pantalla de Fuentes con roles (H5) y el constructor (H6) no se adelantan.

**Dependencias nuevas:** `jinja2` (plantillas de la UI; decisión N17). HTMX y KaTeX se versionan como estáticos (no son dependencias Python).

## H2 — Chunker, lint, generación estricta y verificación (2026-11-04)

**Hecho**
- Chunker v3 (`CHUNKER_VERSION=3`, `services/chunker.py`): fusión de hojas hermanas bajo el mismo padre (también hacia atrás), la introducción diminuta de un padre se une a su primera hoja, sin fragmentos de solo encabezado, subdivisión con `part/parts` sin partir `$$`, código ni tablas, cabecera YAML (`title`, `language`, `build_id`) fuera del contenido. Contexto de generación solo del mismo padre (`parent_intro`, vecinos truncados). Sobre `fixtures/demo-ia`: fragmentos por debajo de `CHUNK_MIN_TOKENS` bajan del 52 % (49 de 95) a ≤ 15 %.
- Reconciliación al re-ingerir (`services/reconcile.py`): mismo encabezado + solapamiento `difflib` ≥ `CHUNK_REMAP_OVERLAP` ⇒ el fragmento antiguo pasa a `superseded`, sus preguntas quedan suspendidas y un `verify_questions` (`reverify`) las re-enlaza si el revisor las aprueba o las retira; sin sustituto ⇒ `missing` y preguntas suspendidas (reversible). Nunca se muestra «obsoleta».
- Lint L01–L12 (`services/lint.py`), `GET /documents/{id}/lint` y `POST /lint`; informe guardado en el documento al ingerir (nunca bloquea).
- Validación V1–V7 (`services/validation.py`) y esquema de generación con explicación obligatoria, sin `source_quote`.
- Estados de pregunta `pending_verification → active → flagged/suspended/retired`; tabla `verifications` sustituye a `judge_decisions` (migración `0003`); `verify_questions` y `fix_question` (un único intento, `VERIFY_FIX_ROUNDS`); dedup D12: igualdad exacta ⇒ `retired`, similitud ≥ 0,88 ⇒ candidatos para el revisor, nunca descarte por umbral. Solo `active` se publica a la app; el resto viaja como tombstone.
- Worker: manejadores `verify_questions` (rúbrica RV-1..6, `qv.verify@1`) y `fix_question` (`qg.fix@1`).
- Verificación real con el modelo local: generar → verificar ⇒ pregunta `active` (2 ejecuciones `ok`, 7 406 tokens de salida).
- Pruebas: Core 320, Worker 8.

**Decisiones tomadas (Propuesto → a confirmar)**
- Mientras el revisor re-verifica contra el texto nuevo, las preguntas del fragmento editado pasan a `suspended` (no se muestran en la app); no hay ronda de corrección en el re-enlace: `bad` ⇒ `retired`.
- Los candidatos a duplicado se calculan con embeddings; sin servidor de embeddings solo actúa la igualdad exacta.
- Se retiran los tipos `judge_qa`/`judge_dedup` y el endpoint de reversión de jueces.

**Dependencias nuevas:** ninguna.

## H1 — Worker, cola, compuerta y diario (2026-11-04)

**Hecho**
- Core: compuerta de la cola (`paused`/`run_n`/`drain`/`window`, `QUEUE_DEFAULT_MODE=paused`); `claim` con motivo (`empty`, `gate_closed`, `window_closed`, `quota_done`) y `retry_after_s`; `heartbeat` con progreso y `cancel_requested`; `fail`; `release` sin gastar intento ni cuota; `result` con `journal_entry` obligatorio, validación por JSON Schema propio y rechazo 422 `invalid_output`. Formato de error único (C6). Administración en `/admin/queue`, `/admin/queue/stop-current`, `/admin/jobs`.
- Tablas nuevas (migración `0002`): `generation_runs`, `queue_control`, `course_journal`, `course_journal_entries`, `embedding_state`; `jobs.profile/cancel_requested/progress`; `questions.run_id/origin`. Tipo `generate_chunk` → `generate_questions`; `journal_compact` compacta el diario al superar `JOURNAL_MAX_TOKENS` y el Core proyecta `output/scratchpad/course.md`.
- Embeddings: interfaz con adaptadores `ollama` y `openai` (`EMBEDDING_API`), prefijos de tarea configurables.
- `worker/` (`flashback_worker`): backend OpenAI-compatible en streaming (JSON schema obligatorio, `enable_thinking`, sin `max_tokens`), bucle con heartbeat, cancelación, presupuesto de contexto (`input_too_large`), validación con reintento, plantillas versionadas (`qg.generate@1`, `journal.compact@1`). El backend `codex_cli` queda como esqueleto para H7.
- Verificación real con `llama-server` (RTX 3060): razonamiento activo + salida restringida por esquema funcionan a la vez sin tocar el contenedor (`docs/LLM.md`). Ciclo completo Core → Worker → LLM: 1 pregunta válida con `run_id` y entrada de diario; ~32 tok/s de salida (3 245 tokens en 102 s). «Detener trabajo actual» liberó el trabajo en 11 s (límite 2 × 15 s).
- Pruebas: Core 290 (incluye humo de migraciones), Worker 8 (backend simulado: reintento de validación, cancelación, `length`, humo claim→result contra un Core en memoria).

**Decisiones tomadas (Propuesto → a confirmar)**
- `stop-current` pausa también la compuerta (`?pause=false` lo evita); si no, el Worker reclamaría el trabajo liberado de inmediato.
- `drain` vuelve a `paused` cuando la cola queda vacía; `release` devuelve la cuota en `run_n`.
- El `fail` reencola mientras queden intentos, salvo `input_too_large` (falla directo).
- El modelo de embeddings se guarda en una tabla de estado única (`embedding_state`), no por vector; `reindex-embeddings` queda pendiente (no se usa hasta H2/H5).
- Los trabajos `judge_*` y su arbitraje por banda desaparecen de la cola; los sustituye `verify_questions` en H2.
- La línea base de velocidad (≈40 tok/s) sigue siendo la medida del usuario; aquí se midieron ~32 tok/s con un prompt corto.
- `generation_runs.model` queda vacío si el perfil del Worker no declara `model`.

**Dependencias nuevas:** `jsonschema` (Core y Worker): el Core valida siempre la salida contra el mismo esquema que entrega al Worker; `httpx` y `pyyaml` en el Worker (cliente HTTP en streaming y perfiles YAML).

## H0 — Línea base, limpieza y renombrado (2026-11-04)

**Hecho**
- Renombrado del producto: `bitacora` → `flashback` (paquete Python `flashback_core`, base `flashback.db`, `es.flashback.mobile`, `FlashbackViewModel`, `FlashbackDatabase`, versión de planificador `flashback-fsrs-5-v1`, workflow de Android).
- Estructura del repositorio: `core/`, `app/`, `fixtures/demo-ia/`, `docs/` (`worker/` llega en H1).
- Retirado: `core/~/`, `ReviewReplayBase` y el conflicto `legacy_before_checkpoint`, migraciones 0001–0007 (sustituidas por una única `0001`), `docs/test-results/`, especificaciones antiguas, PWA (`PwaBackup`, paridad, migración), administración dentro de la app, `SESSION_GOAL_MINUTES`, edición manual de preguntas, sincronización inversa Markdown → preguntas, muestreo de jueces y descarte por banda de similitud (solo queda el descarte por igualdad exacta tras normalizar), tipos de material `exercise`/`exam`, resúmenes y scratchpad como artefactos (`GeneratedArtifact`; el diario llega en H1).
- Migración inicial única `0001` (DDL congelado en `0001_initial.sql` + tablas `vec0` + triggers de sync).
- Pruebas: se borran las del prototipo que cubrían lo retirado; se conservan reviews/replay/FSRS, planificación, sync móvil, estadísticas y autenticación; nueva prueba de actualización desde vacío y de humo H0 (subida y troceo de `fixtures/demo-ia`).

**Decisiones tomadas (Propuesto → a confirmar)**
- La carpeta raíz del repositorio local sigue llamándose `do-not-forget` (el remoto de GitHub no se renombra); la estructura interna sí es la de `flashback/`.
- `qwen36-turboquant-docker/` queda **fuera** del repositorio por indicación del usuario (el plan decía integrarla como `deploy/llm/`); H1 la adapta in situ y documenta el cambio.
- Los defectos 1–8 de la lista de revisión se corrigen en sus hitos (H1/H2/H4/H5/H6), no en H0, porque dependen de ellos.

**Dependencias nuevas:** ninguna.
