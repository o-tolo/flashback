"""G2: grafo de conocimiento (nodos conceptuales, aristas, evidencia) y bloqueo por primer acierto."""
import sqlalchemy as sa
from alembic import op
from flashback_core.config import Settings

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("nodes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("claim", sa.Text),
        sa.Column("semantic_type", sa.String),
        sa.Column("status", sa.String, nullable=False, server_default="candidate"),
        sa.Column("provenance", sa.String, nullable=False, server_default="text"),
        sa.Column("duplicate_of", sa.String(36), sa.ForeignKey("nodes.id", ondelete="SET NULL")),
        sa.Column("reject_reason", sa.String),
        sa.Column("run_id", sa.Integer, sa.ForeignKey("generation_runs.id", ondelete="SET NULL")),
        sa.Column("course_id", sa.Integer, sa.ForeignKey("courses.id", ondelete="SET NULL")),
        sa.Column("chunk_id", sa.Integer, sa.ForeignKey("document_chunks.id", ondelete="SET NULL")),
        sa.Column("embedded_at", sa.DateTime),
        sa.Column("draft", sa.JSON),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.CheckConstraint("status IN ('candidate', 'active', 'stub', 'duplicate', 'rejected', 'suspended')", name="node_status"),
        sa.CheckConstraint("provenance IN ('text', 'inferred', 'external')", name="node_provenance"))
    op.create_index("ix_nodes_status", "nodes", ["status"])
    op.create_index("ix_nodes_course_id", "nodes", ["course_id"])
    op.create_index("ix_nodes_chunk_id", "nodes", ["chunk_id"])
    op.create_table("node_aliases",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("node_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("alias", sa.String, nullable=False),
        sa.Column("origin", sa.String, nullable=False, server_default="extracted"),
        sa.UniqueConstraint("node_id", "alias"))
    op.create_index("ix_node_aliases_node_id", "node_aliases", ["node_id"])
    op.create_table("node_subjects",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("node_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("resolved_node_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="SET NULL")))
    op.create_index("ix_node_subjects_node_id", "node_subjects", ["node_id"])
    op.create_table("node_evidence",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("node_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_id", sa.Integer, sa.ForeignKey("document_chunks.id", ondelete="SET NULL")),
        sa.Column("source_unit_id", sa.Integer, sa.ForeignKey("source_units.id", ondelete="SET NULL")),
        sa.Column("quote", sa.Text),
        sa.Column("locator", sa.String, nullable=False, server_default=""),
        sa.Column("kind", sa.String, nullable=False, server_default="text"),
        sa.Column("run_id", sa.Integer, sa.ForeignKey("generation_runs.id", ondelete="SET NULL")),
        sa.Column("retired_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.CheckConstraint("kind IN ('text', 'inferred', 'external')", name="node_evidence_kind"))
    op.create_index("ix_node_evidence_node_id", "node_evidence", ["node_id"])
    op.create_index("ix_node_evidence_chunk_id", "node_evidence", ["chunk_id"])
    op.create_table("node_edges",
        sa.Column("parent_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("child_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("type", sa.String, primary_key=True),
        sa.Column("run_id", sa.Integer, sa.ForeignKey("generation_runs.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.CheckConstraint("type IN ('requires', 'related', 'contradicts')", name="node_edge_type"),
        sa.CheckConstraint("parent_id <> child_id", name="node_edge_distinct"))
    op.create_index("ix_node_edges_child_id", "node_edges", ["child_id"])
    op.create_table("node_tags",
        sa.Column("node_id", sa.String(36), sa.ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag_id", sa.Integer, sa.ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True))
    bind = op.get_bind()
    bind.exec_driver_sql("ALTER TABLE questions ADD COLUMN node_id VARCHAR(36) REFERENCES nodes(id) ON DELETE SET NULL")
    op.create_index("ix_questions_node_id", "questions", ["node_id"])
    op.create_index("uq_questions_node_type", "questions", ["node_id", "type"], unique=True,
                    sqlite_where=sa.text("node_id IS NOT NULL"))
    bind.exec_driver_sql("ALTER TABLE question_states ADD COLUMN unlocked_at DATETIME")
    bind.exec_driver_sql("ALTER TABLE question_states ADD COLUMN last_correct BOOLEAN")
    dim = Settings().embedding_dim
    bind.exec_driver_sql(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_nodes USING vec0(+node_id TEXT, embedding float[{dim}] distance=cosine)")


def downgrade():
    raise NotImplementedError("sin migración descendente")
