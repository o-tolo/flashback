## @file sync_schema_v2.py
# @brief Captura de snapshots del feed móvil con el estado de desbloqueo y los prerrequisitos del grafo (G7).

"""Esquema de captura v2: igual que `sync_schema_v1` y, en la pregunta, `prerequisite_question_ids`, `attention` y en su estado
`unlocked_at` y `last_correct`. v1 queda congelado (lo usan 0001 y 0005); esta versión sustituye solo los triggers de
`questions` y `question_states`, que son los que proyectan la pregunta."""

from .sync_schema_v1 import COURSE, GROUP  # noqa: F401  (se reexportan: el resto de la captura no cambia)

## @brief SELECT JSON de pregunta y estado con los campos del grafo; {key} es una expresión SQL interna.
QUESTION = """SELECT json_object('id',q.id,'course_id',q.course_id,'type',q.type,
    'payload',json(q.payload),'status',q.status,
    'prerequisite_question_ids',json(CASE WHEN q.prerequisites IS NULL OR q.prerequisites='null' THEN '[]' ELSE q.prerequisites END),'attention',q.attention,
    'state',json((SELECT json_object('stability',s.stability,'difficulty',s.difficulty,
        'due',s.due,'state',s.state,'reps',s.reps,'lapses',s.lapses,'last_review',s.last_review,
        'unlocked_at',s.unlocked_at,
        'last_correct',CASE WHEN s.last_correct IS NULL THEN NULL WHEN s.last_correct THEN json('true') ELSE json('false') END)
        FROM question_states s WHERE s.question_id=q.id))) FROM questions q WHERE q.id={key}"""

_TRIGGERS = [f"flashback_sync_questions_{a}" for a in ("insert", "update", "delete")] + \
            [f"flashback_sync_state_{a}" for a in ("insert", "update", "delete")]


## @brief Sustituye los triggers de pregunta y estado de v1 por los de v2 (idempotente).
# @param connection Conexión SQLAlchemy de la transacción que instala el esquema.
def install_triggers(connection):
    for name in _TRIGGERS:
        connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS {name}")
    for action in ("INSERT", "UPDATE", "DELETE"):
        reference = "OLD.id" if action == "DELETE" else "NEW.id"
        body = ("INSERT INTO sync_changes(entity,entity_id,operation,payload) VALUES ('question',CAST(OLD.id AS TEXT),'delete',NULL);"
                if action == "DELETE" else
                f"INSERT INTO sync_changes(entity,entity_id,operation,payload) SELECT 'question',CAST({reference} AS TEXT),'upsert',({QUESTION.format(key=reference)});")
        connection.exec_driver_sql(f"CREATE TRIGGER flashback_sync_questions_{action.lower()} AFTER {action} ON questions BEGIN {body} END")
    for action in ("INSERT", "UPDATE", "DELETE"):
        reference = "OLD.question_id" if action == "DELETE" else "NEW.question_id"
        connection.exec_driver_sql(f"""CREATE TRIGGER flashback_sync_state_{action.lower()} AFTER {action} ON question_states BEGIN
            INSERT INTO sync_changes(entity,entity_id,operation,payload)
            SELECT 'question',CAST({reference} AS TEXT),'upsert',({QUESTION.format(key=reference)}); END""")


## @brief Vuelve a capturar todas las preguntas con la proyección v2 para que el feed publique los campos nuevos.
# @param connection Conexión SQLAlchemy de la transacción que instala el esquema.
def recapture_questions(connection):
    connection.exec_driver_sql(f"""INSERT INTO sync_changes(entity,entity_id,operation,payload)
        SELECT 'question',CAST(seed.id AS TEXT),'upsert',({QUESTION.format(key='seed.id')}) FROM questions seed
        WHERE EXISTS (SELECT 1 FROM question_states s WHERE s.question_id=seed.id)""")
