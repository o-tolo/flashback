# Flashback

Sistema personal de repaso espaciado perpetuo (FSRS) con tres módulos:

| Carpeta | Módulo | Qué es |
| --- | --- | --- |
| [`core/`](core/README.md) | Core | FastAPI + SQLite (WAL) + sqlite-vec. Autoridad de datos e historial, cola de trabajos, sincronización móvil. |
| `worker/` | Worker | Proceso Python sin UI que reclama trabajos del Core y llama a un LLM (hito H1). |
| [`app/`](app/README.md) | App Android | Kotlin + Compose + Room. Solo contesta preguntas, funciona meses sin Core. |
| `fixtures/` | Semillas de prueba | `demo-ia/`: 51 preguntas MCQ y apuntes de IA para pruebas de humo. |
| `docs/` | Documentación | Registro de cambios y notas por módulo. |

El diseño completo (decisiones vinculantes, contratos, hitos H0–H8) está en el
documento «Flashback — Plan de implementación». El registro de cambios
(`docs/CHANGELOG.md`) deja constancia de cada hito ejecutado.

## Arranque rápido del Core

```bash
cd core
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
export DATA_DIR=./data
alembic upgrade head          # crea flashback.db + tablas vec0
uvicorn flashback_core.main:app
```

`devices.conf` (en `DATA_DIR`): una línea `token rol` por dispositivo, roles
`review | sync | worker | admin`; cabecera `X-Device-Token` en cada petición.

## Pruebas

```bash
cd core && python -m pytest -q
cd app && ./gradlew test
```
