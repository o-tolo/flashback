"""H6: construcciones de apuntes y procedencia de sus unidades."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "note_builds",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("options", sa.JSON, nullable=False),
        sa.Column("outline", sa.JSON),
        sa.Column("provenance", sa.JSON),
        sa.Column("report", sa.JSON),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("started_at", sa.DateTime),
        sa.Column("finished_at", sa.DateTime),
        sa.CheckConstraint("mode IN ('identity', 'synthesis', 'integrate')", name="note_build_mode"),
        sa.CheckConstraint("status IN ('queued', 'inventory', 'planning', 'outline_ready', 'refs', 'writing', "
                           "'linting', 'verifying', 'fixing', 'ready', 'failed', 'cancelled')", name="note_build_status"),
    )
    op.create_index("ix_note_builds_course_id", "note_builds", ["course_id"])
    op.create_table(
        "note_build_sources",
        sa.Column("build_id", sa.Integer, sa.ForeignKey("note_builds.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_id", sa.Integer, sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.UniqueConstraint("build_id", "ordinal"),
    )
    op.create_table(
        "build_section_units",
        sa.Column("build_id", sa.Integer, sa.ForeignKey("note_builds.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("section_path", sa.String, primary_key=True),
        sa.Column("unit_id", sa.Integer, sa.ForeignKey("source_units.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.CheckConstraint("kind IN ('base', 'reference')", name="build_section_unit_kind"),
    )
    op.execute("ALTER TABLE jobs ADD COLUMN build_id INTEGER REFERENCES note_builds(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE jobs ADD COLUMN step VARCHAR")
    op.execute("ALTER TABLE jobs ADD COLUMN step_key VARCHAR")
    op.execute("CREATE UNIQUE INDEX uq_jobs_build_step_key ON jobs (build_id, step, step_key) "
               "WHERE build_id IS NOT NULL")


def downgrade():
    raise NotImplementedError("sin migración descendente")
