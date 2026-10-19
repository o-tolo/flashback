import sqlite3

import sqlite_vec
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings


def make_engine(settings: Settings) -> Engine:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{settings.db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record) -> None:
        dbapi_conn.enable_load_extension(True)
        sqlite_vec.load(dbapi_conn)
        dbapi_conn.enable_load_extension(False)
        dbapi_conn.execute("PRAGMA journal_mode=WAL")
        dbapi_conn.execute("PRAGMA foreign_keys=ON")
        dbapi_conn.execute("PRAGMA synchronous=NORMAL")

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def begin_write(session: Session) -> None:
    if not session.connection().connection.driver_connection.in_transaction:
        session.execute(text("BEGIN IMMEDIATE"))


def _exec(conn, sql: str) -> None:
    # Acepta Connection de SQLAlchemy o conexión cruda sqlite3.
    if hasattr(conn, "exec_driver_sql"):
        conn.exec_driver_sql(sql)
    else:
        conn.execute(sql)


def create_vec_tables(conn, dim: int) -> None:
    """Tablas virtuales vec0: SQL crudo, el autogenerate de Alembic no las detecta."""
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(embedding float[{dim}])")
    _exec(conn, f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_questions USING vec0("
                f"+question_id TEXT, embedding float[{dim}] distance=cosine)")


def drop_vec_tables(conn) -> None:
    for name in ("vec_questions", "vec_chunks"):
        _exec(conn, f"DROP TABLE IF EXISTS {name}")


def init_db(engine: Engine, settings: Settings) -> None:
    """Atajo para tests/arranque local; producción usa `alembic upgrade head`."""
    from .models import Base

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        create_vec_tables(conn, settings.embedding_dim)
        from .sync_schema_v1 import install_triggers, seed_feed, seed_store
        seed_store(conn)
        if not conn.exec_driver_sql("SELECT COUNT(*) FROM sync_changes").scalar():
            seed_feed(conn)
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_sync_entity_seq ON sync_changes(entity,entity_id,seq)")
        install_triggers(conn)
        from .vector_schema_v1 import install_vector_triggers
        install_vector_triggers(conn)
