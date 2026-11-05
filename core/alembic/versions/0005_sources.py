"""H5: fuentes y unidades estructurales."""
import sqlalchemy as sa
from alembic import op
from flashback_core.config import Settings
from flashback_core.source_schema_v1 import install_source_indexes

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("sources",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String, nullable=False, server_default="upload"),
        sa.Column("role", sa.String, nullable=False),
        sa.Column("original_name", sa.String, nullable=False),
        sa.Column("media_type", sa.String, nullable=False),
        sa.Column("relative_dir", sa.String, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("extractor", sa.String, nullable=False),
        sa.Column("extract_status", sa.String, nullable=False),
        sa.Column("extract_warnings", sa.JSON, nullable=False),
        sa.Column("text_tokens", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.UniqueConstraint("course_id", "content_hash"),
        sa.CheckConstraint("kind = 'upload'", name="source_kind"),
        sa.CheckConstraint("role IN ('base', 'reference')", name="source_role"),
        sa.CheckConstraint("extract_status IN ('ok', 'rejected')", name="source_extract_status"))
    op.create_index("ix_sources_course_id", "sources", ["course_id"])
    op.create_table("source_units",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("source_id", sa.Integer, sa.ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("heading_path", sa.String, nullable=False),
        sa.Column("page_start", sa.Integer), sa.Column("page_end", sa.Integer),
        sa.Column("content", sa.Text, nullable=False), sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("tokens", sa.Integer, nullable=False), sa.Column("inventory", sa.JSON),
        sa.Column("integrated_build_id", sa.Integer), sa.Column("embedded_at", sa.DateTime),
        sa.UniqueConstraint("source_id", "ordinal"))
    op.create_index("ix_source_units_source_id", "source_units", ["source_id"])
    install_source_indexes(op.get_bind(), Settings().embedding_dim)


def downgrade():
    raise NotImplementedError("sin migración descendente")
