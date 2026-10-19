"""Esquema inicial: todas las tablas ORM + tablas vec0 (SQL crudo).

La dimensión de los vectores queda fijada por EMBEDDING_DIM en el momento de
ejecutar esta migración (Matryoshka permite bajar a 512/256 antes de migrar).
"""
from pathlib import Path

from alembic import op

from app.config import Settings
from app.db import create_vec_tables, drop_vec_tables

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Captura literal del esquema original, independiente del ORM instalado.
    schema = Path(__file__).with_name("0001_schema.sql").read_text()
    for statement in schema.split(";"):
        if statement.strip():
            op.get_bind().exec_driver_sql(statement)
    create_vec_tables(op.get_bind(), Settings().embedding_dim)


def downgrade() -> None:
    drop_vec_tables(op.get_bind())
    for table in ("review_logs", "question_states", "judge_decisions", "questions",
                  "jobs", "document_chunks", "documents", "course_tags", "tags", "courses"):
        op.drop_table(table)
