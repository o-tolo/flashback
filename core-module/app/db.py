## @file db.py
# @brief Conexiones SQLite WAL, sesiones SQLAlchemy y creación explícita de índices sqlite-vec.

import sqlite3

import sqlite_vec
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings


## @brief Construye el motor de persistencia y registra la configuración de sus conexiones.
# @details Crea DATA_DIR si falta y permite el uso de conexiones desde threads de HTTP. Cada conexión carga
# sqlite-vec y configura WAL, claves foráneas y synchronous=NORMAL.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Motor SQLAlchemy; todavía no crea el esquema de tablas.
# @exception OSError si no puede crearse el directorio de datos.
def make_engine(settings: Settings) -> Engine:
    # Cada aplicación comparte el motor; check_same_thread permite usar sus conexiones desde workers HTTP.
    # El hook configura cada conexión nueva, no solo la primera que abre la base.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{settings.db_path}",
        connect_args={"check_same_thread": False},
    )

    ## @brief Prepara una conexión física recién abierta por el pool.
    # @details Habilita temporalmente la carga de extensiones para sqlite-vec y vuelve a deshabilitarla antes
    # de aplicar los PRAGMA del Core.
    # @param dbapi_conn Conexión sqlite3 nueva que el hook inicializa antes de entregarla a SQLAlchemy.
    # @param _record Registro del pool que exige la firma del evento; no se utiliza.
    # @return None; modifica la conexión recibida.
    # @exception sqlite3.Error si falla cargar la extensión o ejecutar un PRAGMA.
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record) -> None:
        # La carga de extensiones se habilita solo para sqlite-vec; WAL permite leer mientras otro escribe.
        # foreign_keys aplica cascadas y referencias; synchronous=NORMAL mantiene el compromiso de durabilidad elegido.
        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")
        dbapi_conn.execute("PRAGMA synchronous=NORMAL")

    return engine


## @brief Crea sesiones con control explícito de flush y expiración.
# @details autoflush=False evita escrituras implícitas al consultar; los servicios deben hacer flush cuando
# dependan de altas pendientes. expire_on_commit=False conserva resultados serializables después de confirmar.
# @param engine Motor SQLAlchemy conectado a SQLite con los hooks de conexión del Core.
# @return Factoría sessionmaker asociada al motor recibido.
def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    # autoflush=False exige flush explícito antes de consultas dependientes de altas aún no confirmadas.
    # expire_on_commit=False permite serializar resultados sin volver a consultar tras cada commit.
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


## @brief Reserva el escritor SQLite si todavía no existe una transacción real.
# @details Inspecciona in_transaction de sqlite3 y ejecuta BEGIN IMMEDIATE solo cuando procede. Evita carreras
# entre leer una condición y escribir su resultado sin anidar BEGIN.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return None; la confirmación o rollback siguen perteneciendo al llamador.
# @exception sqlalchemy.exc.OperationalError si la base no puede reservarse para escritura.
def begin_write(session: Session) -> None:
    # BEGIN IMMEDIATE reserva el escritor antes de leer datos que decidirán la escritura.
    # Se consulta la transacción real de sqlite3 para no abrir otra dentro de una ya activa.
    if not session.connection().connection.driver_connection.in_transaction:
        session.execute(text("BEGIN IMMEDIATE"))


## @brief Ejecuta SQL interno con una conexión SQLAlchemy o sqlite3.
# @details Selecciona exec_driver_sql cuando existe y usa execute para conexiones DB-API; no abre ni confirma
# una transacción por su cuenta.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @param sql Sentencia SQL construida por el Core, no por entrada libre del cliente.
# @return None; los efectos quedan en la conexión recibida.
def _exec(conn, sql: str) -> None:
    # Acepta Connection de SQLAlchemy o conexión cruda sqlite3.
    if hasattr(conn, "exec_driver_sql"):
        conn.exec_driver_sql(sql)
    else:
        conn.execute(sql)


## @brief Crea los dos índices virtuales vec0 si todavía no existen.
# @details vec_chunks utiliza rowid como identidad del chunk. vec_questions conserva el UUID como columna
# auxiliar y usa distancia coseno. La dimensión se fija al crear cada tabla.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @param dim Número de componentes de cada vector; debe coincidir con el modelo remoto y las tablas vec0.
# @return None; deja disponibles ambas tablas virtuales.
# @note No sustituye migraciones ni cambia dimensiones de tablas existentes.
def create_vec_tables(conn, dim: int) -> None:
    """Tablas virtuales vec0: SQL crudo, el autogenerate de Alembic no las detecta."""
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding float[{dim}])")
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_questions USING vec0("
                f"+question_id TEXT, embedding float[{dim}] distance=cosine)")


## @brief Retira explícitamente los índices vectoriales de preguntas y fragmentos.
# @details DROP TABLE IF EXISTS permite que el llamador limpie instalaciones de prueba o ejecute un downgrade
# aunque un índice ya no exista.
# @param conn Conexión SQLAlchemy o sqlite3 sobre la que se ejecutan las sentencias.
# @return None; elimina información vectorial en la transacción del llamador.
# @note Operación destructiva para vectores; no modifica por sí misma las tablas del dominio.
def drop_vec_tables(conn) -> None:
    for name in ("vec_questions", "vec_chunks"):
        _exec(conn, f"DROP TABLE IF EXISTS {name}")


## @brief Inicializa un almacén nuevo con el esquema actual para pruebas y uso local.
# @details Crea tablas ORM, vec0, General y SyncMeta. Si el feed está vacío incorpora el catálogo inicial,
# instala su índice y los triggers de réplica y limpieza vectorial.
# @param engine Motor SQLAlchemy conectado a SQLite con los hooks de conexión del Core.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return None; confirma las operaciones de inicialización.
# @note Las actualizaciones de producción deben usar Alembic; create_all no migra una base antigua.
def init_db(engine: Engine, settings: Settings) -> None:
    """Atajo para tests/arranque local; producción usa `alembic upgrade head`."""
    from .models import Base

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        # Las pruebas crean también tablas virtuales, grupo General y captura de cambios como las migraciones.
        # Solo se siembra el catálogo si el feed está vacío; después los triggers capturan nuevas escrituras.
        create_vec_tables(conn, settings.embedding_dim)
        from .sync_schema_v1 import install_triggers, seed_feed, seed_store
        seed_store(conn)
        if not conn.exec_driver_sql("SELECT COUNT(*) FROM sync_changes").scalar():
            seed_feed(conn)
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_sync_entity_seq ON sync_changes(entity,entity_id,seq)")
        install_triggers(conn)
        from .vector_schema_v1 import install_vector_triggers
        install_vector_triggers(conn)
