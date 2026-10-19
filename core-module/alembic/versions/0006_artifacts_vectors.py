"""Artefactos Markdown reparables y limpieza vectorial de material no vigente."""

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("generated_artifacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Integer(), sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(), nullable=False), sa.Column("relative_path", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("projection_dirty", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("projection_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False), sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("course_id", "relative_path"))
    from app.vector_schema_v1 import install_vector_triggers
    connection = op.get_bind()
    connection.exec_driver_sql("DELETE FROM vec_questions WHERE question_id IN (SELECT id FROM questions WHERE status<>'active')")
    connection.exec_driver_sql("UPDATE questions SET embedded_at=NULL WHERE status<>'active'")
    install_vector_triggers(connection)


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT COUNT(*) FROM generated_artifacts").scalar():
        raise RuntimeError("Artefactos persistentes: restaura un backup completo para volver a 0005")
    for name in ("bitacora_vec_question_status", "bitacora_vec_question_delete", "bitacora_vec_chunk_delete"):
        connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_table("generated_artifacts")
