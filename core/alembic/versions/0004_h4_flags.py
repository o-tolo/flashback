"""H4: marcas de revisión de la app (question_flags)."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "question_flags",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("question_id", sa.String(36), sa.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_id", sa.String, nullable=False, server_default=""),
        sa.Column("flagged_at", sa.DateTime, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("batch_job_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_question_flags_question_id", "question_flags", ["question_id"])


def downgrade() -> None:
    raise NotImplementedError("sin migración descendente")
