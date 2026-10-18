# do-not-forget

**Bitácora** — sistema personal de repaso espaciado. Este repo contiene el
**Core**: servidor autoalojado monousuario (FastAPI + SQLite + sqlite-vec) que
orquesta estado y persistencia. No ejecuta modelos localmente; el LLM y los
embeddings viven en el PC con GPU y se consumen por HTTP.

## Arranque

```bash
cd core-module
pip install -e '.[dev]'
export DATA_DIR=./data
alembic upgrade head          # crea bitacora.db + tablas vec0
uvicorn app.main:app
```

`devices.conf` (en `DATA_DIR`): una línea `token rol` por dispositivo, roles
`review | sync | worker | admin`. Cabecera `X-Device-Token` en cada petición.

## Estructura

- `app/config.py` — todo lo tunable (env vars, tabla 1.7 de la spec)
- `app/models.py` — modelo de datos (sección 1.5)
- `app/services/jobs.py` — cola pull con leases (claim atómico)
- `app/services/results.py` — pipeline de recepción: validación → dedup → alta
- `app/services/ingest.py` — chunker Markdown, diff por hash, rescan
- `app/services/projection.py` — proyección a disco y sync inversa manual
- `app/scheduler/fsrs.py` — FSRS-5 propio tras interfaz `Scheduler`
- `app/routers/` — API REST (worker, review, admin)

Tests: `pytest`, desde `core-module/`.

Los hitos C0 y C1 corrigen estados de repaso, procedencia y sincronización.
Consulta [cambios, contratos y pruebas](core-module/docs/C0-C1.md) antes de
actualizar una base existente con `alembic upgrade head`. La migración `0002`
repara estados ausentes y conserva los progresos existentes.

El hito C2 añade validación MCQ compartida, chunker sin pérdida de contenido
sustantivo y reversión administrativa de jueces con proyecciones coherentes.
Consulta [contratos, migración 0003 y pruebas de C2](core-module/docs/C2.md).

Los hitos C3–C6 de `Prompt-Codex-completar-Bitacora-Core.md` siguen pendientes:
sesiones para PWA, revisiones offline desordenadas, estadísticas y funciones
restantes. No se implementa todavía PWA ni worker.
