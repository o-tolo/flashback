"""G7: desbloqueo por primer acierto, prerrequisitos efectivos y etiqueta de atención en el feed móvil."""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    bind.exec_driver_sql("ALTER TABLE questions ADD COLUMN prerequisites JSON")
    bind.exec_driver_sql("ALTER TABLE questions ADD COLUMN attention VARCHAR")
    # Desbloqueo y último resultado desde el historial (el replay canónico de ahora en adelante los mantiene).
    bind.exec_driver_sql("""UPDATE question_states SET
        unlocked_at=(SELECT MIN(r.reviewed_at) FROM review_logs r WHERE r.question_id=question_states.question_id AND r.correct=1),
        last_correct=(SELECT r.correct FROM review_logs r WHERE r.question_id=question_states.question_id
                      ORDER BY r.reviewed_at DESC, r.id DESC LIMIT 1)""")
    from flashback_core.sync_schema_v2 import install_triggers, recapture_questions
    install_triggers(bind)
    recapture_questions(bind)


def downgrade():
    raise NotImplementedError("sin migración descendente")
