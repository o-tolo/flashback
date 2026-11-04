"""H2: chunker v3, lint, estados de pregunta, verificaciones (sustituyen a judge_decisions)."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for ddl in (
        "ALTER TABLE documents ADD COLUMN title VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE documents ADD COLUMN build_id INTEGER",
        "ALTER TABLE documents ADD COLUMN lint_status VARCHAR NOT NULL DEFAULT 'ok'",
        "ALTER TABLE documents ADD COLUMN lint_report JSON",
        "ALTER TABLE document_chunks ADD COLUMN parent_path VARCHAR NOT NULL DEFAULT ''",
        "ALTER TABLE document_chunks ADD COLUMN part INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE document_chunks ADD COLUMN parts INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE document_chunks ADD COLUMN superseded_by INTEGER REFERENCES document_chunks(id) ON DELETE SET NULL",
        "ALTER TABLE document_chunks ADD COLUMN status VARCHAR NOT NULL DEFAULT 'active'",
        "ALTER TABLE questions ADD COLUMN payload_version INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE questions ADD COLUMN replaces_id VARCHAR(36) REFERENCES questions(id) ON DELETE SET NULL",
        "ALTER TABLE questions ADD COLUMN flag_rejections INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE jobs ADD COLUMN parent_job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL",
    ):
        op.execute(ddl)
    op.create_table(
        "verifications",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("target_kind", sa.String, nullable=False),
        sa.Column("target_id", sa.String, nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("heading_path", sa.String, nullable=True),
        sa.Column("verdict", sa.String, nullable=False),
        sa.Column("category", sa.String, nullable=True),
        sa.Column("dup_of", sa.String, nullable=True),
        sa.Column("user_right", sa.Boolean, nullable=True),
        sa.Column("reviewer", sa.String, nullable=False, server_default=""),
        sa.Column("run_id", sa.Integer, sa.ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("job_id", sa.Integer, sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_verifications_target_id", "verifications", ["target_id"])
    op.drop_table("judge_decisions")
    op.execute("UPDATE jobs SET status='failed', error='tipo retirado en H2' "
               "WHERE type IN ('judge_qa','judge_dedup') AND status IN ('pending','claimed')")


def downgrade() -> None:
    raise NotImplementedError("sin migración descendente")
