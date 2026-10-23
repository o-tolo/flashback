## @file sync_schema_v1.py
# @brief Captura transaccional congelada de snapshots para el protocolo de réplica v1.

"""Esquema de captura v1 congelado, compartido por 0005 e init_db.

Los triggers SQLite guardan snapshots sin depender de sesiones ORM ni servicios.
Una revisión futura debe conservar este módulo y crear su propia versión.
"""

import secrets
import uuid

## @brief SELECT JSON del curso con grupo, tags ordenados y timestamps; {key} representa una expresión SQL
# interna.
COURSE = """SELECT json_object('id',c.id,'slug',c.slug,'name',c.name,
    'description',c.description,'review_group_id',c.review_group_id,
    'tags',json((SELECT json_group_array(name) FROM
        (SELECT t.name FROM tags t JOIN course_tags ct ON ct.tag_id=t.id
         WHERE ct.course_id=c.id ORDER BY t.name))),
    'created_at',c.created_at,'updated_at',c.updated_at) FROM courses c WHERE c.id={key}"""
## @brief SELECT JSON de identidad, nombre, peso, habilitación y timestamps de un grupo de repaso.
GROUP = """SELECT json_object('id',g.id,'name',g.name,'weight',g.weight,'enabled',g.enabled,
    'created_at',g.created_at,'updated_at',g.updated_at) FROM review_groups g WHERE g.id={key}"""
## @brief SELECT JSON de pregunta y estado FSRS anidado; conserva payload para filtrar/publicar el snapshot
# histórico.
QUESTION = """SELECT json_object('id',q.id,'course_id',q.course_id,'type',q.type,
    'payload',json(q.payload),'status',q.status,
    'state',json((SELECT json_object('stability',s.stability,'difficulty',s.difficulty,
        'due',s.due,'state',s.state,'reps',s.reps,'lapses',s.lapses,'last_review',s.last_review)
        FROM question_states s WHERE s.question_id=q.id))) FROM questions q WHERE q.id={key}"""


# COURSE, GROUP y QUESTION describen snapshots completos; {key} se sustituye por referencias SQL internas.
# El orden de tags estabiliza la proyección y el subobjeto state recoge el FSRS vigente de cada pregunta.
## @brief Construye el INSERT SQL que guarda un snapshot completo de una entidad.
# @details Inserta entity/entity_id/operation/payload en sync_changes dentro del trigger que modifica el
# dominio; rollback revierte ambos cambios conjuntamente.
# @param entity Nombre público del tipo: course, review_group o question.
# @param key Expresión SQL interna que identifica la fila, por ejemplo NEW.id.
# @param projection Plantilla SELECT JSON con marcador {key} para recuperar el estado completo.
# @return Sentencia SQL terminada en punto y coma para insertar un upsert.
def _capture(entity, key, projection):
    # La captura forma parte de la transacción del cambio original: un rollback descarta también el feed.
    return ("INSERT INTO sync_changes(entity,entity_id,operation,payload) "
            f"SELECT '{entity}',CAST({key} AS TEXT),'upsert',({projection.format(key=key)});")


## @brief Instala captura idempotente de escrituras y relaciones que afectan a la réplica.
# @details INSERT/UPDATE recapturan snapshots y DELETE guarda tombstones con OLD. Cambios de estados, tags y
# asociaciones actualizan la entidad pública correspondiente; guardas impiden cursos sin grupo.
# @param connection Conexión SQLAlchemy de la transacción que instala o inicializa el esquema.
# @return None; crea triggers en la transacción del llamador.
# @note Este módulo es compartido por la revisión 0005 y la inicialización de pruebas; nuevas reglas requieren
# otra versión.
def install_triggers(connection):
    # Altas/cambios generan upsert completo; DELETE registra tombstone usando la identidad anterior OLD.
    # Las tablas auxiliares recapturan la entidad pública afectada aunque la escritura no pase por el ORM.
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


## @brief Inicializa General y la identidad del almacén sin sustituir datos existentes.
# @details INSERT OR IGNORE mantiene el grupo 1 y SyncMeta 1 cuando ya existen. Un almacén nuevo recibe epoch
# UUID y un secreto aleatorio para firmar sus cursores.
# @param connection Conexión SQLAlchemy de la transacción que instala o inicializa el esquema.
# @return None; deja la siembra pendiente de la transacción exterior.
# @note Restaurar un backup antes de reconectar móviles requiere renovar epoch/secret para evitar cursores de
# otra historia.
def seed_store(connection):
    # INSERT OR IGNORE conserva General y la identidad de una base ya inicializada.
    # epoch identifica su historia de réplica y secret firma cursores; restaurar un backup exige renovarlos.
    connection.exec_driver_sql("""INSERT OR IGNORE INTO review_groups
        (id,name,weight,enabled,created_at,updated_at) VALUES (1,'General',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""")
    connection.exec_driver_sql("INSERT OR IGNORE INTO sync_meta(id,epoch,secret) VALUES (1,?,?)",
                               (str(uuid.uuid4()), secrets.token_hex(32)))


## @brief Incorpora el catálogo preexistente al registro incremental.
# @details Genera snapshots completos de grupos, cursos y preguntas en orden de tipo; no filtra repasabilidad
# aquí porque la proyección móvil aplica sus reglas al descargar.
# @param connection Conexión SQLAlchemy de la transacción que instala o inicializa el esquema.
# @return None; inserta cambios en la transacción del llamador.
# @note El llamador debe usarla solo al iniciar el feed; no desduplica si se repite sobre un feed ya poblado.
def seed_feed(connection):
    # La primera siembra incorpora las entidades preexistentes para que bootstrap no dependa de futuras ediciones.
    for table, entity, projection in (("review_groups", "review_group", GROUP),
                                       ("courses", "course", COURSE), ("questions", "question", QUESTION)):
        connection.exec_driver_sql(f"""INSERT INTO sync_changes(entity,entity_id,operation,payload)
            SELECT '{entity}',CAST(seed.id AS TEXT),'upsert',({projection.format(key='seed.id')}) FROM {table} seed""")
