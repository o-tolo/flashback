"""Triggers de limpieza vectorial v1, sin eliminar historia relacional."""


def install_vector_triggers(connection):
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_question_status
        AFTER UPDATE OF status ON questions WHEN NEW.status<>'active' BEGIN
        DELETE FROM vec_questions WHERE question_id=NEW.id;
        UPDATE questions SET embedded_at=NULL WHERE id=NEW.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_question_delete
        AFTER DELETE ON questions BEGIN DELETE FROM vec_questions WHERE question_id=OLD.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_chunk_delete
        AFTER DELETE ON document_chunks BEGIN DELETE FROM vec_chunks WHERE rowid=OLD.id; END""")
