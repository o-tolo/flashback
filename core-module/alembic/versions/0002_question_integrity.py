"""Procedencia persistente, retiradas reversibles y reparación de estados.

0001 importa Base dinámicamente. Las comprobaciones de columnas permiten
actualizar tanto bases antiguas reales como instalaciones vacías, sin reescribirla.
"""

from alembic import op
import sqlalchemy as sa

from app.scheduler.fsrs import FSRSScheduler
from app.scheduler.base import CardState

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
    # No usar modelos presentes: una revisión posterior puede añadir columnas.
    missing = connection.execute(sa.text("""SELECT q.id FROM questions q
        WHERE NOT EXISTS (SELECT 1 FROM question_states s WHERE s.question_id=q.id)
        AND (q.status='active' OR EXISTS (SELECT 1 FROM review_logs r WHERE r.question_id=q.id))
        ORDER BY q.id""")).scalars().all()
    ratings = {"again": 1, "hard": 2, "good": 3, "easy": 4}
    scheduler = FSRSScheduler()
    for question_id in missing:
        state = CardState()
        logs = connection.execute(sa.text("""SELECT rating, reviewed_at FROM review_logs
            WHERE question_id=:id ORDER BY reviewed_at, id"""), {"id": question_id})
        from datetime import datetime
        for rating, reviewed_at in logs:
            state = scheduler.schedule(state, ratings[rating], datetime.fromisoformat(reviewed_at))
        connection.execute(sa.text("""INSERT INTO question_states
            (question_id, stability, difficulty, due, state, reps, lapses, last_review)
            VALUES (:question_id, :stability, :difficulty, :due, :state, :reps, :lapses, :last_review)"""),
            {"question_id": question_id, **vars(state)})


def downgrade() -> None:
    raise RuntimeError(
        "0002 conserva procedencia histórica: restaura una copia de DATA_DIR para volver a 0001"
    )
