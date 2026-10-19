"""Versiones de artefactos y alcance de reversiones de dedup."""

import json
from alembic import op
from app.content_versions_v1 import payload_hash

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    connection.exec_driver_sql("ALTER TABLE generated_artifacts ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
    connection.exec_driver_sql("ALTER TABLE generated_artifacts ADD COLUMN last_job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL")
    connection.exec_driver_sql("ALTER TABLE judge_decisions ADD COLUMN question_content_hash VARCHAR(64)")
    connection.exec_driver_sql("ALTER TABLE judge_decisions ADD COLUMN related_content_hash VARCHAR(64)")
    rows = connection.exec_driver_sql("""SELECT d.id,q.payload,r.payload FROM judge_decisions d
        JOIN questions q ON q.id=d.question_id JOIN questions r ON r.id=d.related_question_id
        WHERE d.kind='dedup' AND d.reverted=1 AND d.verdict IN ('dropped','duplicate')""").all()
    for decision_id, question, related in rows:
        connection.exec_driver_sql("UPDATE judge_decisions SET question_content_hash=?,related_content_hash=? WHERE id=?",
            (payload_hash(json.loads(question)), payload_hash(json.loads(related)), decision_id))


def downgrade():
    connection = op.get_bind()
    if connection.exec_driver_sql("SELECT COUNT(*) FROM generated_artifacts").scalar() or connection.exec_driver_sql(
        "SELECT COUNT(*) FROM judge_decisions WHERE reverted=1 AND kind='dedup' AND question_content_hash IS NOT NULL").scalar():
        raise RuntimeError("Versiones/decisiones persistentes: restaura un backup completo para volver a 0006")
    for column in ("related_content_hash", "question_content_hash"):
        op.drop_column("judge_decisions", column)
    op.drop_column("generated_artifacts", "last_job_id")
    op.drop_column("generated_artifacts", "revision")
