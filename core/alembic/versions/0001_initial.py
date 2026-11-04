"""Esquema inicial de Flashback.

El DDL está congelado en 0001_initial.sql (modelos del hito H0); los hitos
posteriores añaden sus propias revisiones con operaciones explícitas. Las
tablas vec0 y los triggers de sincronización/limpieza vectorial se crean con
SQL crudo porque el autogenerate de Alembic no los detecta.
"""

from pathlib import Path

from alembic import op

from flashback_core.config import Settings
from flashback_core.db import create_vec_tables
from flashback_core.sync_schema_v1 import install_triggers, seed_feed, seed_store
from flashback_core.vector_schema_v1 import install_vector_triggers

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _statements(sql: str):
    return [chunk.strip() for chunk in sql.split(";\n") if chunk.strip()]


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _statements((Path(__file__).with_suffix(".sql")).read_text(encoding="utf-8")):
        bind.exec_driver_sql(statement)
    create_vec_tables(bind, Settings().embedding_dim)
    seed_store(bind)
    seed_feed(bind)
    bind.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_sync_entity_seq ON sync_changes(entity,entity_id,seq)")
    install_triggers(bind)
    install_vector_triggers(bind)


def downgrade() -> None:
    raise NotImplementedError("no hay migración descendente de la base inicial")
