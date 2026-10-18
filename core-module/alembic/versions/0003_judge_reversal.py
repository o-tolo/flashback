"""Contexto de reversión de jueces y versión del chunker para reindexación manual."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    existing = {column["name"] for column in sa.inspect(connection).get_columns("judge_decisions")}
    # 0001 importa el modelo actual al crear una base vacía; no reescribirla.
    for definition in ("previous_status VARCHAR", "previous_source_suspended BOOLEAN", "reverted_at DATETIME"):
        if definition.split()[0] not in existing:
            connection.exec_driver_sql(f"ALTER TABLE judge_decisions ADD COLUMN {definition}")
    if "chunker_version" not in {column["name"] for column in sa.inspect(connection).get_columns("documents")}:
        connection.exec_driver_sql("ALTER TABLE documents ADD COLUMN chunker_version INTEGER NOT NULL DEFAULT 1")


def downgrade() -> None:
    op.drop_column("documents", "chunker_version")
    # Solo se retiran metadatos de C2, nunca decisiones, preguntas o reseñas.
    for name in ("reverted_at", "previous_source_suspended", "previous_status"):
        op.drop_column("judge_decisions", name)
