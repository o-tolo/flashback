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

## Bitácora Android

[app-module](app-module/README.md) es la aplicación Android nativa Kotlin + Jetpack
Compose. Usa Room, sincronización Core–Mobile v1 y respuestas offline con UUID
inmutables. FSRS sigue exclusivamente en Core. Requiere JDK 17, SDK Android 35 y
Android 8.0 o posterior para instalar.

```sh
cd app-module
./gradlew test lintDebug assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Conecta con URL absoluta y token review. Emulador debug: `http://10.0.2.2:8000`;
teléfono por USB: `adb reverse tcp:8000 tcp:8000` y `http://127.0.0.1:8000`,
activando HTTP local de debug. LAN/VPN y release utilizan HTTPS confiable.

La [PWA original](app-module-web-legacy/README.md) está preservada en
`app-module-web-legacy/`; desde ese directorio siguen disponibles `npm ci`,
`npm run dev`, `npm run check` y sus pruebas. Antes de retirarla, sigue la
[migración de datos](app-module/docs/MIGRATION_FROM_PWA.md).
Consulta el [informe de equivalencia](app-module/docs/PARITY.md) y las
[pruebas Android](app-module/docs/TESTING.md) para las garantías y límites verificados.
