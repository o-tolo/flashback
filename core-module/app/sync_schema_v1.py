"""Esquema de captura v1 congelado, compartido por 0005 e init_db.

Los triggers SQLite guardan snapshots sin depender de sesiones ORM ni servicios.
Una revisión futura debe conservar este módulo y crear su propia versión.
"""

import secrets
import uuid

COURSE = """SELECT json_object('id',c.id,'slug',c.slug,'name',c.name,
    'description',c.description,'review_group_id',c.review_group_id,
    'tags',json((SELECT json_group_array(name) FROM
        (SELECT t.name FROM tags t JOIN course_tags ct ON ct.tag_id=t.id
         WHERE ct.course_id=c.id ORDER BY t.name))),
    'created_at',c.created_at,'updated_at',c.updated_at) FROM courses c WHERE c.id={key}"""
GROUP = """SELECT json_object('id',g.id,'name',g.name,'weight',g.weight,'enabled',g.enabled,
    'created_at',g.created_at,'updated_at',g.updated_at) FROM review_groups g WHERE g.id={key}"""
QUESTION = """SELECT json_object('id',q.id,'course_id',q.course_id,'type',q.type,
    'payload',json(q.payload),'status',q.status,
    'state',json((SELECT json_object('stability',s.stability,'difficulty',s.difficulty,
        'due',s.due,'state',s.state,'reps',s.reps,'lapses',s.lapses,'last_review',s.last_review)
        FROM question_states s WHERE s.question_id=q.id))) FROM questions q WHERE q.id={key}"""


def _capture(entity, key, projection):
    return ("INSERT INTO sync_changes(entity,entity_id,operation,payload) "
            f"SELECT '{entity}',CAST({key} AS TEXT),'upsert',({projection.format(key=key)});")


def install_triggers(connection):
    for table, entity, projection in (
        ("courses", "course", COURSE), ("review_groups", "review_group", GROUP),
        ("questions", "question", QUESTION),
    ):
        for action in ("INSERT", "UPDATE", "DELETE"):
            reference = "OLD.id" if action == "DELETE" else "NEW.id"
            body = (f"INSERT INTO sync_changes(entity,entity_id,operation,payload) "
                    f"VALUES ('{entity}',CAST({reference} AS TEXT),'delete',NULL);") if action == "DELETE" else _capture(entity, reference, projection)
            connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS bitacora_sync_{table}_{action.lower()}
                AFTER {action} ON {table} BEGIN {body} END""")
    for action in ("INSERT", "UPDATE", "DELETE"):
        reference = "OLD.question_id" if action == "DELETE" else "NEW.question_id"
        connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS bitacora_sync_state_{action.lower()}
            AFTER {action} ON question_states BEGIN {_capture('question', reference, QUESTION)} END""")
    for action, reference in (("INSERT", "NEW.course_id"), ("DELETE", "OLD.course_id")):
        connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS bitacora_sync_course_tags_{action.lower()}
            AFTER {action} ON course_tags BEGIN {_capture('course', reference, COURSE)} END""")
    connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS bitacora_sync_tag_update AFTER UPDATE ON tags BEGIN
        INSERT INTO sync_changes(entity,entity_id,operation,payload)
        SELECT 'course',CAST(ct.course_id AS TEXT),'upsert',({COURSE.format(key='ct.course_id')})
        FROM course_tags ct WHERE ct.tag_id=NEW.id; END""")
    # ALTER ADD REFERENCES de SQLite exige columna inicialmente nullable.
    # Estas guardas imponen un grupo único no nulo también en bases migradas.
    for action in ("INSERT", "UPDATE"):
        connection.exec_driver_sql(f"""CREATE TRIGGER IF NOT EXISTS bitacora_sync_course_group_{action.lower()}
            BEFORE {action} ON courses WHEN NEW.review_group_id IS NULL BEGIN
            SELECT RAISE(ABORT,'course requires review group'); END""")


def seed_store(connection):
    connection.exec_driver_sql("""INSERT OR IGNORE INTO review_groups
        (id,name,weight,enabled,created_at,updated_at) VALUES (1,'General',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""")
    connection.exec_driver_sql("INSERT OR IGNORE INTO sync_meta(id,epoch,secret) VALUES (1,?,?)",
                               (str(uuid.uuid4()), secrets.token_hex(32)))


def seed_feed(connection):
    for table, entity, projection in (("review_groups", "review_group", GROUP),
                                       ("courses", "course", COURSE), ("questions", "question", QUESTION)):
        connection.exec_driver_sql(f"""INSERT INTO sync_changes(entity,entity_id,operation,payload)
            SELECT '{entity}',CAST(seed.id AS TEXT),'upsert',({projection.format(key='seed.id')}) FROM {table} seed""")
