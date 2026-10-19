"""Snapshots de réplica, cursores y fundamento de grupos para el catálogo móvil."""

from alembic import op
import sqlalchemy as sa

from app.sync_schema_v1 import install_triggers, seed_feed, seed_store

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("review_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), unique=True, nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("weight > 0", name="positive_group_weight"), sqlite_autoincrement=True)
    op.create_table("sync_meta", sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("epoch", sa.String(), nullable=False), sa.Column("secret", sa.String(), nullable=False))
    op.create_table("sync_changes",
        sa.Column("seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("entity", sa.String(), nullable=False), sa.Column("entity_id", sa.String(), nullable=False),
        sa.Column("operation", sa.String(), nullable=False), sa.Column("payload", sa.JSON(), nullable=True),
        sqlite_autoincrement=True)
    op.create_index("ix_sync_entity_seq", "sync_changes", ["entity", "entity_id", "seq"])
    connection = op.get_bind()
    connection.exec_driver_sql("ALTER TABLE courses ADD COLUMN review_group_id INTEGER REFERENCES review_groups(id)")
    seed_store(connection)
    connection.exec_driver_sql("UPDATE courses SET review_group_id=1 WHERE review_group_id IS NULL")
    seed_feed(connection)
    install_triggers(connection)


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT COUNT(*) FROM review_groups WHERE id<>1 OR name<>'General' OR weight<>1 OR enabled<>1").scalar():
        raise RuntimeError("Grupos configurados: restaura el backup completo para volver a 0004")
    for (name,) in connection.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'bitacora_sync_%'").all():
        connection.exec_driver_sql(f'DROP TRIGGER "{name}"')
    op.drop_column("courses", "review_group_id")
    op.drop_table("sync_changes")
    op.drop_table("sync_meta")
    op.drop_table("review_groups")
