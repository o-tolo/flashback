"""Esquema inicial: todas las tablas ORM + tablas vec0 (SQL crudo).

La dimensión de los vectores queda fijada por EMBEDDING_DIM en el momento de
ejecutar esta migración (Matryoshka permite bajar a 512/256 antes de migrar).
"""
from alembic import op

from app.config import Settings
from app.db import create_vec_tables, drop_vec_tables
from app.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())
    create_vec_tables(op.get_bind(), Settings().embedding_dim)


def downgrade() -> None:
    drop_vec_tables(op.get_bind())
    Base.metadata.drop_all(op.get_bind())
