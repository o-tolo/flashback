"""Procedencia persistente, retiradas reversibles y reparación de estados.

0001 importa Base dinámicamente. Las comprobaciones de columnas permiten
actualizar tanto bases antiguas reales como instalaciones vacías, sin reescribirla.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.scheduler.fsrs import FSRSScheduler
from app.services.questions import repair_question_states

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    additions = {
        "documents": [
            "deleted_at DATETIME", "projection_dirty BOOLEAN NOT NULL DEFAULT 0",
            "projection_error TEXT",
        ],
        "document_chunks": ["retired_at DATETIME"],
        "questions": [
            "source_document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL",
            "source_suspended BOOLEAN NOT NULL DEFAULT 0",
        ],
        "jobs": ["invalidated_at DATETIME"],
    }
    for table, definitions in additions.items():
        existing = {column["name"] for column in sa.inspect(connection).get_columns(table)}
        for definition in definitions:
            if definition.split()[0] not in existing:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {definition}")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_questions_source_document_id ON questions(source_document_id)"
    )
    connection.exec_driver_sql("""UPDATE questions SET source_document_id = (
        SELECT document_id FROM document_chunks WHERE document_chunks.id = questions.chunk_id
    ) WHERE source_document_id IS NULL AND chunk_id IS NOT NULL""")
    session = Session(bind=connection)
    repair_question_states(session, FSRSScheduler())
    session.flush()


def downgrade() -> None:
    raise RuntimeError(
        "0002 conserva procedencia histórica: restaura una copia de DATA_DIR para volver a 0001"
    )
