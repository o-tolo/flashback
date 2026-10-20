# do-not-forget

**Bitácora** — sistema personal de repaso espaciado. Este repo contiene el
**Core**: servidor autoalojado monousuario (FastAPI + SQLite + sqlite-vec) que
orquesta estado y persistencia. No ejecuta modelos localmente; el LLM y los
embeddings viven en el PC con GPU y se consumen por HTTP.

## Arranque y actualización

```bash
cd core-module
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r docs/test-requirements.txt
pip install -e '.[dev]'
export DATA_DIR=./data
alembic upgrade head          # crea bitacora.db + tablas vec0
uvicorn app.main:app
```

`devices.conf` (en `DATA_DIR`): una línea `token rol` por dispositivo, roles
`review | sync | worker | admin`. Cabecera `X-Device-Token` en cada petición.
`/health` es público; `/docs` y `/openapi.json` requieren token. OpenAPI declara
el esquema `DeviceToken` y los DTO móviles. Crear `devices.conf` con tokens propios
antes de usar las rutas protegidas.

Para una instalación existente, realizar primero la
[copia consistente y actualización](core-module/docs/MIGRACION_BACKUP.md).
Las revisiones nuevas son 0004–0007; conservan estados, historial y UUID. No usar
`create_all` ni borrar la BD para actualizar. Los archivos de DATA_DIR son portables.

## Estructura

- `app/config.py` — todo lo tunable (env vars, tabla 1.7 de la spec)
- `app/models.py` — modelo de datos (sección 1.5)
- `app/services/jobs.py` — cola pull con leases (claim atómico)
- `app/services/results.py` — pipeline de recepción: validación → dedup → alta
- `app/services/ingest.py` — chunker Markdown, diff por hash, rescan
- `app/services/projection.py` — proyección a disco y sync inversa manual
- `app/services/artifacts.py` — resúmenes/scratchpad persistentes y reparables
- `app/services/replay.py` — replay cronológico versionado y checkpoints heredados
- `app/services/mobile_sync.py` — bootstrap/deltas paginados y cursores firmados
- `app/services/planning.py` — selección diaria, cuotas y grupos ponderados
- `app/services/stats.py` — cobertura, estadísticas y racha por meta local
- `app/scheduler/fsrs.py` — FSRS-5 propio tras interfaz `Scheduler`
- `app/routers/` — API REST (worker, review, admin)

## Contratos y verificación

Core preparado para empezar la PWA: F0–F6 completados y **539 pruebas** correctas
en la verificación final, salida 0. El informe enlazado conserva comando, entorno
y resultados JUnit originales.

El flujo incluye ingestión Markdown, generación manual, cola con leases,
validación/dedup, artefactos Markdown, repaso y reconciliación móvil. Embeddings
apagados dejan pendientes; el Core sigue sirviendo preguntas y aceptando reseñas.
El escaneo de archivos se solicita manualmente con `POST /admin/rescan`.

- [API Core–Mobile](core-module/docs/CORE_MOBILE_API.md): autenticación, réplica
  parcial, outbox, conflictos, selección offline, grupos, estadísticas y worker.
- [Finalización F0–F6](core-module/docs/FINALIZACION_CORE.md): decisiones,
  migraciones, resultados y estado de aceptación.
- [Ejemplos HTTP ejecutados](core-module/docs/test-results/mobile-api-examples.json)
  y [OpenAPI efectivo](core-module/docs/test-results/core-openapi.json).
- Antecedentes comprobados: [C0–C1](core-module/docs/C0-C1.md) y
  [C2](core-module/docs/C2.md).

Pruebas desde `core-module/`, sin LLM, GPU ni Internet:

```bash
python -m pytest -q --tb=short --junitxml=docs/test-results/local-full.xml
```

La batería usa SQLite WAL y sqlite-vec reales, HTTP con TestClient, workers
simulados, migraciones, backups, concurrencia y fallos de red/disco.
Los resultados finales reproducibles constan en el informe F0–F6.

La PWA y el worker GPU se desarrollan por separado. Quedan fuera recuerdo
asistido, FSRS en TypeScript y replanificación exacta durante varios días sin Core.

## Bitácora Mobile

La PWA de repaso está en [app-module](app-module/README.md), como proyecto Vue 3
independiente. Descarga el catálogo mediante Core–Mobile v1, conserva sesiones y
respuestas en IndexedDB y sincroniza resultados con UUID inmutables. El Core sigue
siendo la autoridad de FSRS, estadísticas y planificación persistente.

Desde `app-module`: `npm ci`, `npm run dev`. Para compilar y comprobar:
`npm run check`, `npm run test:e2e` y `npm run test:core`. El navegador usa el proxy
`/api`; el despliegue instalable requiere HTTPS fuera de localhost. Los requisitos,
pruebas y límites verificados constan en la documentación del módulo.
