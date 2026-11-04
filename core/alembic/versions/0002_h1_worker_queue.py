"""H1: perfiles y control de jobs, generation_runs, compuerta, diario y estado de embeddings."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generation_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("profile", sa.String, nullable=False, server_default=""),
        sa.Column("backend", sa.String, nullable=False, server_default=""),
        sa.Column("model", sa.String, nullable=False, server_default=""),
        sa.Column("prompt_id", sa.String, nullable=False, server_default=""),
        sa.Column("prompt_version", sa.Integer, nullable=False, server_default="0"),
        sa.Column("params", sa.JSON, nullable=False),
        sa.Column("input_hash", sa.String, nullable=False, server_default=""),
        sa.Column("tokens_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer, nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer, nullable=False, server_default="0"),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="1"),
        sa.Column("outcome", sa.String, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("prompt_text", sa.Text, nullable=True),
        sa.Column("started_at", sa.DateTime, nullable=True),
        sa.Column("finished_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_generation_runs_job_id", "generation_runs", ["job_id"])
    op.create_table(
        "queue_control",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("mode", sa.String, nullable=False, server_default="paused"),
        sa.Column("remaining", sa.Integer, nullable=False, server_default="0"),
        sa.Column("window_start", sa.String, nullable=True),
        sa.Column("window_end", sa.String, nullable=True),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "course_journal",
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("content", sa.Text, nullable=False, server_default=""),
        sa.Column("tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "course_journal_entries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("entry", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("compacted_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_course_journal_entries_course_id", "course_journal_entries", ["course_id"])
    op.create_table(
        "embedding_state",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("model", sa.String, nullable=False),
        sa.Column("dim", sa.Integer, nullable=False),
    )
    # SQLite solo admite ADD COLUMN con REFERENCES si el valor por defecto es NULL.
    op.execute("ALTER TABLE jobs ADD COLUMN profile VARCHAR NOT NULL DEFAULT 'generate'")
    op.execute("ALTER TABLE jobs ADD COLUMN cancel_requested BOOLEAN NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE jobs ADD COLUMN progress JSON")
    op.create_index("ix_jobs_profile", "jobs", ["profile"])
    op.execute("ALTER TABLE questions ADD COLUMN run_id INTEGER REFERENCES generation_runs(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE questions ADD COLUMN origin VARCHAR NOT NULL DEFAULT 'generated'")
    op.execute("UPDATE jobs SET type='generate_questions' WHERE type='generate_chunk'")
    op.execute("UPDATE jobs SET type='journal_compact', profile='build' WHERE type='update_scratchpad'")


def downgrade() -> None:
    raise NotImplementedError("sin migración descendente")
