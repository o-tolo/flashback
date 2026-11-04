# Flashback Core

Servidor autoalojado monousuario: FastAPI, SQLite en WAL con sqlite-vec y la
carpeta `DATA_DIR` (base de datos, `devices.conf`, `courses/<slug>/...`). No
ejecuta modelos de lenguaje: la cola es *pull* y el Worker la consume.

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
export DATA_DIR=./data
alembic upgrade head
uvicorn flashback_core.main:app
python -m pytest -q
```

El contrato con el móvil (sync v1) está en [`docs/CORE_MOBILE_API.md`](docs/CORE_MOBILE_API.md).
`GET /health` es público; el resto de rutas requieren `X-Device-Token`.

## Estructura

- `flashback_core/config.py`: toda clave ajustable (variables de entorno).
- `flashback_core/models.py`: modelo de datos SQLAlchemy.
- `flashback_core/services/`: lógica (cola, ingesta, reviews, replay, planificación, sync móvil).
- `flashback_core/scheduler/`: FSRS-5 propio tras la interfaz `Scheduler`.
- `flashback_core/routers/`: API REST.
- `alembic/`: una migración inicial (`0001`) y una revisión por hito.
