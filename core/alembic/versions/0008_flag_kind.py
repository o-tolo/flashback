"""Marcas con tipo: pregunta errónea o mejora de explicación."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("question_flags", sa.Column("kind", sa.String, nullable=False, server_default="wrong"))


def downgrade():
    op.drop_column("question_flags", "kind")
