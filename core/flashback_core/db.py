## @file db.py
# @brief Conexiones SQLite WAL, sesiones SQLAlchemy y creación explícita de índices sqlite-vec.

import sqlite3

import sqlite_vec
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings


## @brief Construye el motor de persistencia y registra la configuración de sus conexiones.
# @details Crea DATA_DIR si falta y registra el hook que carga sqlite-vec y activa WAL y claves foráneas.
# @param settings Configuración de DATA_DIR y la ruta de flashback.db.
# @return Motor SQLAlchemy; todavía no crea el esquema de tablas.
# @exception OSError si no puede crearse el directorio de datos.
def make_engine(settings: Settings) -> Engine:
    # Creamos el motor compartido y permitimos usar sus conexiones desde los hilos HTTP.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{settings.db_path}",
        connect_args={"check_same_thread": False},
    )

    ## @brief Prepara una conexión física recién abierta por el pool.
    # @details Carga sqlite-vec con las extensiones habilitadas y después las deshabilita. Configura WAL,
    # foreign_keys y synchronous=NORMAL.
    # @param dbapi_conn Conexión sqlite3 nueva que el hook inicializa antes de entregarla a SQLAlchemy.
    # @param _record Registro del pool que exige la firma del evento; no se utiliza.
    # @exception sqlite3.Error si falla cargar la extensión o ejecutar un PRAGMA.
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record) -> None:
        # Cargamos sqlite-vec antes de deshabilitar las extensiones y configurar la conexión.
        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")
        dbapi_conn.execute("PRAGMA synchronous=NORMAL")

    engine.flashback_settings = settings
    return engine


## @brief Crea sesiones con control explícito de flush y expiración.
# @details Desactiva autoflush para escribir solo al solicitarlo y conserva los valores de las instancias
# después de commit.
# @param engine Motor SQLAlchemy conectado a SQLite con los hooks de conexión del Core.
# @return Factoría sessionmaker asociada al motor recibido.
def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    from .services.backup import install_question_events
    install_question_events(factory, engine.flashback_settings)
    from .services.prerequisites import install_prerequisite_events
    install_prerequisite_events(factory)
    return factory


## @brief Reserva el escritor SQLite si todavía no existe una transacción real.
# @details Consulta in_transaction de sqlite3 y ejecuta BEGIN IMMEDIATE si todavía no hay una transacción
# abierta.
# @param session Sesión cuya conexión se reserva para escritura.
# @exception sqlalchemy.exc.OperationalError si la base no puede reservarse para escritura.
def begin_write(session: Session) -> None:
    # Reservamos la escritura solo si sqlite3 todavía no tiene una transacción abierta.
    if not session.connection().connection.driver_connection.in_transaction:
        session.execute(text("BEGIN IMMEDIATE"))


## @brief Ejecuta SQL interno con una conexión SQLAlchemy o sqlite3.
# @details Usa exec_driver_sql con SQLAlchemy y execute con sqlite3; conserva la transacción del llamador.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @param sql Sentencia SQL construida por el Core, no por entrada libre del cliente.
def _exec(conn, sql: str) -> None:
    # Elegimos el método de ejecución según el tipo de conexión.
    if hasattr(conn, "exec_driver_sql"):
        conn.exec_driver_sql(sql)
    else:
        conn.execute(sql)


## @brief Crea los dos índices virtuales vec0 si todavía no existen.
# @details Crea vec_chunks con el ID del fragmento como rowid y vec_questions con UUID y distancia coseno.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @param dim Número de componentes de cada vector; debe coincidir con el modelo remoto y las tablas vec0.
# @note No sustituye migraciones ni cambia dimensiones de tablas existentes.
def create_vec_tables(conn, dim: int) -> None:
    """Tablas virtuales vec0: SQL crudo, el autogenerate de Alembic no las detecta."""
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_units USING vec0(embedding float[{dim}] distance=cosine)")
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding float[{dim}])")
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_questions USING vec0("
                f"+question_id TEXT, embedding float[{dim}] distance=cosine)")
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_nodes USING vec0("
                f"+node_id TEXT, embedding float[{dim}] distance=cosine)")


## @brief Retira explícitamente los índices vectoriales de preguntas y fragmentos.
# @details Ejecuta DROP TABLE IF EXISTS para vec_questions y vec_chunks en la conexión recibida.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @note Operación destructiva para vectores; no modifica por sí misma las tablas del dominio.
def drop_vec_tables(conn) -> None:
    for name in ("vec_questions", "vec_chunks", "vec_nodes"):
        _exec(conn, f"DROP TABLE IF EXISTS {name}")


## @brief Inicializa un almacén nuevo con el esquema actual para pruebas y uso local.
# @details Crea las tablas y vec0, siembra el almacén e instala los triggers. Si el feed está vacío, incorpora
# el catálogo inicial.
# @param engine Motor SQLAlchemy conectado a SQLite con los hooks de conexión del Core.
# @param settings Configuración que fija la dimensión de los vectores de prueba.
# @note Las actualizaciones de producción deben usar Alembic; create_all no migra una base antigua.
def init_db(engine: Engine, settings: Settings) -> None:
    """Atajo para tests/arranque local; producción usa `alembic upgrade head`."""
    from .models import Base

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        # Creamos los índices vectoriales y sembramos General y SyncMeta para las pruebas.
        create_vec_tables(conn, settings.embedding_dim)
        from .source_schema_v1 import install_source_indexes
        install_source_indexes(conn, settings.embedding_dim)
        from .sync_schema_v1 import install_triggers, seed_feed, seed_store
        seed_store(conn)
        if not conn.exec_driver_sql("SELECT COUNT(*) FROM sync_changes").scalar():
            seed_feed(conn)
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_sync_entity_seq ON sync_changes(entity,entity_id,seq)")
        install_triggers(conn)
        from .sync_schema_v2 import install_triggers as install_triggers_v2
        install_triggers_v2(conn)  # v2 sustituye los triggers de pregunta y estado (G7)
        from .vector_schema_v1 import install_vector_triggers
        install_vector_triggers(conn)
