"""Migraciones reales desde 0001 congelada y desde una base vacía."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.db import create_vec_tables, make_engine


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("legacy", [False, True])
def test_upgrade_preserves_legacy_data_and_repairs_states(settings, monkeypatch, legacy):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    engine = make_engine(settings)
    if legacy:
        with engine.connect() as connection:
            connection.connection.driver_connection.executescript(
                (ROOT / "tests/fixtures/schema_0001.sql").read_text()
            )
            create_vec_tables(connection, settings.embedding_dim)
            connection.execute(text("""INSERT INTO courses
                (id, slug, name, description, created_at, updated_at)
                VALUES (1, 'legacy', 'Anterior', '', '2026-01-01', '2026-01-01')"""))
            connection.execute(text("""INSERT INTO documents
                (id, course_id, relative_path, material_type, language, content_hash, created_at, updated_at)
                VALUES (1, 1, 'input/apuntes/a.md', 'note', 'es', 'hash', '2026-01-01', '2026-01-01')"""))
            connection.execute(text("""INSERT INTO document_chunks
                (id, document_id, ordinal, heading_path, content, content_hash, created_at, updated_at)
                VALUES (1, 1, 0, 'A', 'Contenido', 'hash', '2026-01-01', '2026-01-01')"""))
            for question_id, status in [("active", "active"), ("history", "suspended"),
                                        ("untouched", "active"), ("dropped", "suspended")]:
                connection.execute(text("""INSERT INTO questions
                    (id, course_id, chunk_id, type, payload, status, created_at, updated_at)
                    VALUES (:id, 1, 1, 'mcq', '{}', :status, '2026-01-01', '2026-01-01')"""),
                    {"id": question_id, "status": status})
            connection.execute(text("""INSERT INTO question_states
                (question_id, stability, difficulty, state, reps, lapses)
                VALUES ('untouched', 9, 4, 'review', 7, 2)"""))
            connection.execute(text("""INSERT INTO review_logs
                (id, question_id, rating, correct, elapsed_ms, reviewed_at, received_at)
                VALUES ('review', 'history', 'good', 1, 6000, '2026-01-02 12:00:00', '2026-01-03 12:00:00')"""))
            connection.execute(text("INSERT INTO vec_chunks(rowid, embedding) VALUES (1, :vector)"),
                               {"vector": str([1.0] + [0.0] * 1023)})
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
            connection.execute(text("INSERT INTO alembic_version VALUES ('0001')"))
            connection.commit()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    assert "source_document_id" in {column["name"] for column in inspect(engine).get_columns("questions")}
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        from alembic.script import ScriptDirectory
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == ScriptDirectory.from_config(config).get_current_head()
        assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        if legacy:
            assert connection.execute(text("SELECT COUNT(*) FROM review_logs")).scalar() == 1
            states = dict(connection.execute(text("SELECT question_id, reps FROM question_states")).all())
            assert states == {"active": 0, "history": 1, "untouched": 7}
            assert connection.execute(text("SELECT stability FROM question_states WHERE question_id='untouched'")).scalar() == 9
            assert connection.execute(text("SELECT COUNT(*) FROM questions WHERE source_document_id=1")).scalar() == 4
            assert connection.execute(text("SELECT COUNT(*) FROM vec_chunks")).scalar() == 1
            assert connection.execute(text("SELECT chunker_version FROM documents WHERE id=1")).scalar() == 1
    engine.dispose()


def test_upgrade_real_0002_preserves_judgments_and_supports_legacy_reversal(settings, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app.main import create_app
    from tests.conftest import headers
    from tests.test_integrity import PAYLOAD

    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    engine = make_engine(settings)
    with engine.connect() as connection:
        connection.connection.driver_connection.executescript((ROOT / "tests/fixtures/schema_0001.sql").read_text())
        create_vec_tables(connection, settings.embedding_dim)
        connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('0001')")
        connection.commit()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "0002")
    assert "previous_status" not in {column["name"] for column in inspect(engine).get_columns("judge_decisions")}
    assert "chunker_version" not in {column["name"] for column in inspect(engine).get_columns("documents")}
    with engine.begin() as connection:
        connection.exec_driver_sql("""INSERT INTO courses
            (id, slug, name, description, created_at, updated_at)
            VALUES (1, 'legacy', 'Anterior', '', '2026-01-01', '2026-01-01')""")
        connection.exec_driver_sql("""INSERT INTO documents
            (id, course_id, relative_path, material_type, language, content_hash, created_at, updated_at)
            VALUES (1, 1, 'input/apuntes/a.md', 'note', 'es', 'hash', '2026-01-01', '2026-01-01')""")
        connection.exec_driver_sql("""INSERT INTO document_chunks
            (id, document_id, ordinal, heading_path, content, content_hash, created_at, updated_at)
            VALUES (1, 1, 0, 'A', 'Contenido', 'hash', '2026-01-01', '2026-01-01')""")
        connection.execute(text("""INSERT INTO questions
            (id, course_id, chunk_id, source_document_id, type, payload, status, created_at, updated_at)
            VALUES ('legacy-question', 1, 1, 1, 'mcq', :payload, 'suspended', '2026-01-01', '2026-01-01')"""),
            {"payload": json.dumps(PAYLOAD)})
        for decision_id, verdict, reverted in [(1, "invalid", 0), (2, "valid", 1)]:
            connection.execute(text("""INSERT INTO judge_decisions
                (id, kind, question_id, verdict, reasoning, reverted, created_at, updated_at)
                VALUES (:id, 'qa', 'legacy-question', :verdict, 'Registro previo', :reverted, '2026-01-01', '2026-01-01')"""),
                {"id": decision_id, "verdict": verdict, "reverted": reverted})
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM judge_decisions").scalar() == 2
        assert connection.exec_driver_sql("SELECT previous_status FROM judge_decisions WHERE id=1").scalar() is None
        assert connection.exec_driver_sql("SELECT reverted_at FROM judge_decisions WHERE id=2").scalar() is None
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    application = create_app(settings)
    with TestClient(application) as client:
        response = client.post("/admin/judge-decisions/1/revert", headers=headers("admin"))
        assert response.status_code == 200, response.text
        assert response.json()["question_status"] == "active"
    application.state.engine.dispose()
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT reps FROM question_states WHERE question_id='legacy-question'").scalar() == 0
    command.downgrade(config, "0002")
    with engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM questions").scalar() == 1
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM judge_decisions").scalar() == 2
    command.upgrade(config, "head")
    engine.dispose()
