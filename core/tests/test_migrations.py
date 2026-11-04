"""Las migraciones crean una base limpia equivalente a los modelos."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from flashback_core.db import make_engine
from flashback_core.models import Base


def test_upgrade_from_empty_matches_models_and_seeds(settings, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "head")
    engine = make_engine(settings)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        for name, table in Base.metadata.tables.items():
            assert name in tables, f"falta la tabla {name}"
            actual = {c["name"] for c in inspector.get_columns(name)}
            assert {c.name for c in table.columns} == actual, f"columnas distintas en {name}"
        assert {"vec_chunks", "vec_questions"} <= tables
        with engine.connect() as conn:
            assert conn.execute(text("SELECT name FROM review_groups WHERE id=1")).scalar() == "General"
            triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))}
        assert "flashback_sync_questions_insert" in triggers
    finally:
        engine.dispose()
