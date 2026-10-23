## @file vector_schema_v1.py
# @brief Triggers de limpieza de vec0 que preservan preguntas y su historial relacional.

"""Triggers de limpieza vectorial v1, sin eliminar historia relacional."""


## @brief Instala limpieza vectorial automática ante suspensión y borrados.
# @details Un status distinto de active retira el vector y pone embedded_at a NULL. Borrar preguntas o chunks
# limpia sus filas vec0, que no participan en claves foráneas del ORM.
# @param connection Conexión SQLAlchemy de la transacción que instala o inicializa el esquema.
# @return None; crea los triggers si todavía no existen.
# @note Restaurar una pregunta no reinserta su vector; queda pendiente de vectorización sin bloquear el
# repaso.
def install_vector_triggers(connection):
    # Suspender retira el vector y su marcador, dejando la pregunta y el historial listos para restauración.
    # Los borrados limpian vec0 porque sus filas virtuales no participan en cascadas de claves foráneas.
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_question_status
        AFTER UPDATE OF status ON questions WHEN NEW.status<>'active' BEGIN
        DELETE FROM vec_questions WHERE question_id=NEW.id;
        UPDATE questions SET embedded_at=NULL WHERE id=NEW.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_question_delete
        AFTER DELETE ON questions BEGIN DELETE FROM vec_questions WHERE question_id=OLD.id; END""")
    connection.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS bitacora_vec_chunk_delete
        AFTER DELETE ON document_chunks BEGIN DELETE FROM vec_chunks WHERE rowid=OLD.id; END""")
