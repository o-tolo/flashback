# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Qué es

Flashback: sistema personal (monousuario) de repaso espaciado. Tres piezas independientes que solo hablan por HTTP:

- **`core/`** — FastAPI + SQLite (WAL) + sqlite-vec. Guarda contenido, historial, cola de trabajos y sirve la UI web (`/ui/`, Jinja2 + HTMX). **No ejecuta ningún LLM.**
- **`worker/`** — proceso Python *pull*: reclama trabajos al Core y llama a un backend LLM. No expone ningún puerto.
- **`app/`** — app Android (Kotlin, Compose, Room). Solo contesta preguntas offline y sincroniza (sync v1); la administración es solo web.

El plan de diseño («Flashback — Plan de implementación», hitos H0–H8) vive **fuera** del repo. Docs en `docs/` (INSTALL, UI, LLM, VERIFY, BUILDER, BACKUP, NETWORK, GRAFO, CHANGELOG); contrato móvil en `core/docs/CORE_MOBILE_API.md`. El servidor LLM local (Docker, llama-server/Strata) es otro proyecto, también fuera del repo.

Idioma: texto de usuario, docs, comentarios y commits en español; identificadores de código en inglés.

## Comandos

```bash
# Core (Python >= 3.12)
cd core && pip install -e '.[dev]'
export DATA_DIR=./data && alembic upgrade head
uvicorn flashback_core.main:app
python -m pytest -q                                  # suite completa
python -m pytest -q tests/test_ui_smoke.py -k home   # un archivo / un test

# Worker
cd worker && pip install -e . && python -m pytest -q
python -m flashback_worker                           # necesita CORE_URL, WORKER_TOKEN, WORKER_PROFILES_FILE

# CLI del Core (migrate, devices add/list, backup, doctor...)
flashback-core --help
flashback-core graph {extract,advance,stats,refresh,reset-questions}   # grafo de conocimiento (docs/GRAFO.md)

# Android (JDK 17, SDK 35); CI en .github/workflows/android.yml
cd app && ./scripts/verify.sh        # = ./gradlew test lintDebug assembleDebug assembleDebugAndroidTest
cd app && RUN_CORE_TESTS=1 ./scripts/verify.sh   # además prueba la app contra el Core de este repositorio (RealCoreTest; CORE_TEST_PYTHON)
```

Core y Worker se instalan en un venv de usuario con `deploy/install.sh` (`~/.local/share/flashback`, config en `~/.config/flashback/*.env`, unidades systemd de usuario). La instalación **no es editable**: tras cambiar código hay que `pip install --force-reinstall --no-deps <repo>/core` (y `/worker`) en ese venv y reiniciar `flashback-core` / `flashback-worker`. El instalador nunca arranca el Worker solo. Para pruebas usa un venv aparte con instalación editable.

## Arquitectura

### Cola pull Core ↔ Worker
El Worker llama a `POST /jobs/claim`, `/{id}/heartbeat`, `/release`, `/fail`, `/result` (token de rol `worker`). El Core decide qué entregar:
- **Compuerta** (`queue_control.mode`: `paused` / `run_n` / `drain` / `window`): con `paused` no se entrega nada aunque haya trabajos; es la causa habitual de «no pasa nada».
- Orden: prioridad DESC (manual 10 > verificación/juez 5 > masivo 0), luego `created_at`. Una generación manual hace esperar a las verificaciones.
- La salud del backend LLM solo se registra al arrancar el Worker; no filtra reclamaciones.

### Pipeline de preguntas
Markdown/PDF → ingesta (`services/ingest.py`, `chunker.py`, extractores en `services/extractors/`) → *chunks* → trabajo `generate_questions` → preguntas nacen `pending_verification` → `verify_questions` → (si falla) `fix_question` → `active`. Solo `active` llega al móvil. Reglas de lint L01–L12 (`services/lint.py`), validación V1–V6 (`services/validation.py`), deduplicación por embeddings (`services/dedup.py`). Las respuestas de repaso se reproducen con FSRS-5 propio (`scheduler/fsrs.py`) tras la interfaz `Scheduler`; `services/replay.py` y `mobile_sync.py` mantienen el canónico del Core.
- Constructor de apuntes (`services/builds.py`, trabajos `build_*`, UI `/ui/builds`): modos identidad / síntesis / integración, con paso de aprobación de esquema.
- Copias (`services/backup.py`): instantánea SQLite periódica y volcado de preguntas a disco (`flush_questions`); el middleware comprueba si toca copia.

### Backends del Worker (`worker/flashback_worker/`)
- `profiles.py` / `config.py` leen `WORKER_PROFILES_FILE` (YAML: `backends` + `profiles` `generate`, `build`, `verify`). Cada perfil apunta a un backend y modelo.
- `backends/openai_chat.py`: exige API tipo llama-server (`/health`, `/props` con `n_ctx`, `chat/completions` en streaming, `response_format: json_schema`, `reasoning_content`).
- `backends/codex_cli.py`: `codex exec --output-schema`, sin streaming. Envía contenido a un servicio externo: `generate`/`build` exigen `allow_external: true` (si no, el Worker no arranca; ver `config.external_allowed`). `deploy/switch-worker-profile.sh local|codex [--restart]` cambia entre perfiles; el ejemplo está en `deploy/worker-profiles.codex.example.yaml`.
- `handlers/` (uno por tipo de trabajo) + `prompts/`; `validate.py` aplica el esquema de salida.
- Strata (motor de `qwen36-turboquant-docker/`) no habla formato llama-server: se usa delante un adaptador (`adapter/llama_adapter.py`, fuera del repo).

### Grafo de conocimiento (`docs/GRAFO.md`)
La unidad de generación es el **nodo conceptual** (nombre, `claim`, cita literal) con aristas `requires` (prerrequisitos), no el fragmento. Una pregunta por nodo (`questions.node_id`, índice único). Trabajos pull nuevos: `extract_nodes` → `judge_nodes` → `verify_nodes` → `link_parents` → `adopt_stub` → `node_question` (+ `verify_questions`/`fix_question`, ahora en lote); el avance lo hace el Core al recibir cada resultado (`services/nodes.py`, `links.py`, `verification.py`) y `graph advance` es la red de seguridad.
- La selección `weighted-finish-v4` (`services/planning.py`, `domain/Planning.kt`) es v3 (bloquea preguntas nuevas hasta acertar sus prerrequisitos) más un enfriamiento de 24 h: lo repasado hace menos solo rellena al final de la cola; `services/prerequisites.py` aplana los prerrequisitos y los recalcula solo antes de cada commit que toque el grafo (gancho de sesión). La app no conoce el grafo: recibe `prerequisite_question_ids`, `attention`, `unlocked_at` y `last_correct`. Los vectores portables (`core/tests/fixtures/planning_v1.json`) los comparten Core y app.
- Los triggers del feed móvil están congelados por versión (`sync_schema_v1.py` para 0001/0005, `sync_schema_v2.py` desde 0010): un cambio del feed crea otra versión, no edita la anterior.
- Despliegue: primero el APK y después el Core. Salud: `graph stats`, `GET /admin/graph`, `/ui/graph`.

### UI web (`core/flashback_core/ui/`)
`router.py` (todas las rutas), `templates/` (Jinja2), `static/app.css` (CSS plano, sin build), `labels.py` (tablas de textos en español y filtros Jinja: estados, tipos de trabajo, reglas de lint). Los identificadores internos se conservan en BD/API; en pantalla se traducen vía `labels.py` — añadir un estado o tipo de trabajo nuevo implica añadir su etiqueta allí. Auth: cookie HttpOnly + CSRF, token de rol `admin`. La cabecera muestra el estado del Worker/compuerta en todas las páginas (`system_status`).

### Datos y configuración
- Toda clave ajustable del Core está en `core/flashback_core/config.py` (pydantic-settings, variables de entorno). `DATA_DIR` contiene la BD, `devices.conf` (tokens y roles `review`/`sync`/`worker`/`admin`) y `courses/<slug>/...`.
- Migraciones Alembic en `core/alembic/versions` (`0001` inicial, con `0001_initial.sql` junto a ella, y una revisión por hito). `models.py` es el modelo SQLAlchemy.
- Todas las rutas salvo `GET /health` requieren `X-Device-Token`.

## Convenciones

- Python con comentarios estilo Doxygen (`## @brief`, `# @param`, `# @return`) en el Core (véase `main.py`).
- Los tests de Core usan `Settings` con `data_dir` en `tmp_path` por test y un embedder simulado (`tests/conftest.py`, `helpers.py`); `test_ui_smoke.py` cubre las páginas de la UI y debe actualizarse al añadir una pantalla.
- Se hace un commit y push (`origin`, rama principal) al terminar cada hito; los cambios fuera del plan se commitean pero no se suben sin pedirlo.
- `docs/CHANGELOG.md` registra cada cambio relevante, incluidos hallazgos pendientes del modelo local.
