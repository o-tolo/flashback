"""Versión del planificador y checkpoints de historiales incompletos."""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("review_logs", sa.Column("scheduler_version", sa.String(), nullable=False,
                                        server_default="bitacora-fsrs-5-v1"))
    op.create_table("review_replay_bases",
        sa.Column("question_id", sa.String(36), sa.ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("through_at", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False))


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT COUNT(*) FROM review_replay_bases").scalar():
        raise RuntimeError("Checkpoints persistentes: restaura el backup completo para volver a 0003")
    op.drop_table("review_replay_bases")
    op.drop_column("review_logs", "scheduler_version")
