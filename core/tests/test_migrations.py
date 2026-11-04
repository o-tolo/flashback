"""La migración inicial crea una base limpia lista para usar."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from flashback_core.db import make_engine


def test_upgrade_from_empty_creates_schema_triggers_and_seed(settings, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "head")
    engine = make_engine(settings)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {"courses", "documents", "document_chunks", "questions", "question_states",
                "review_logs", "jobs", "sync_changes", "sync_meta", "vec_chunks", "vec_questions"} <= tables
        assert "review_replay_bases" not in tables and "generated_artifacts" not in tables
        with engine.connect() as conn:
            assert conn.execute(text("SELECT name FROM review_groups WHERE id=1")).scalar() == "General"
            assert conn.execute(text("SELECT COUNT(*) FROM sync_meta")).scalar() == 1
            triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))}
        assert "flashback_sync_questions_insert" in triggers
    finally:
        engine.dispose()
