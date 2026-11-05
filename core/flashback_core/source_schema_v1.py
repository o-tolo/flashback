"""Índices de unidades de referencia y limpieza al borrar."""


def install_source_indexes(conn, dim):
    conn.exec_driver_sql("CREATE VIRTUAL TABLE IF NOT EXISTS fts_units USING fts5(content, heading_path)")
    conn.exec_driver_sql(f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_units USING vec0(embedding float[{dim}] distance=cosine)")
    conn.exec_driver_sql("""CREATE TRIGGER IF NOT EXISTS flashback_unit_delete AFTER DELETE ON source_units BEGIN
        DELETE FROM fts_units WHERE rowid=OLD.id;
        DELETE FROM vec_units WHERE rowid=OLD.id;
    END""")
