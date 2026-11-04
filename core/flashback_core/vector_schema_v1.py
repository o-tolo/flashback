## @file vector_schema_v1.py
# @brief Triggers de limpieza de vec0 que preservan preguntas y su historial relacional.

"""Triggers de limpieza vectorial v1, sin eliminar historia relacional."""


## @brief Instala limpieza vectorial automática ante suspensión y borrados.
# @details Al suspender, elimina el vector y vacía embedded_at. Los borrados retiran las filas de vec0
# asociadas al UUID o al ID del chunk.
# @param connection Conexión SQLAlchemy de la transacción que instala o inicializa el esquema.
# @note Restaurar una pregunta no reinserta su vector; queda pendiente de vectorización sin bloquear el
# repaso.
def install_vector_triggers(connection):
    # Retiramos el vector al suspender y limpiamos vec0 al borrar preguntas o fragmentos.
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS flashback_vec_question_status
        AFTER UPDATE OF status ON questions WHEN NEW.status<>'active' BEGIN
        DELETE FROM vec_questions WHERE question_id=NEW.id;
        UPDATE questions SET embedded_at=NULL WHERE id=NEW.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS flashback_vec_question_delete
        AFTER DELETE ON questions BEGIN DELETE FROM vec_questions WHERE question_id=OLD.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS flashback_vec_chunk_delete
        AFTER DELETE ON document_chunks BEGIN DELETE FROM vec_chunks WHERE rowid=OLD.id; END""")
