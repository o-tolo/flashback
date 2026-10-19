"""Actualizaciones reales desde cada revisión, con backup y vec0."""

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.db import make_engine
from tests.test_integrity import PAYLOAD

ROOT = Path(__file__).resolve().parents[1]
QID = "12345678-1234-5678-1234-567812345678"
RID = "87654321-4321-8765-4321-876543218765"


@pytest.mark.parametrize("revision", ["0001", "0002", "0003"])
def test_upgrade_matrix_with_backup_preserves_content(settings, monkeypatch, tmp_path, revision):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, revision)
    engine = make_engine(settings)
    vector = json.dumps([1.0] + [0.0] * 1023)
    with engine.begin() as c:
        c.exec_driver_sql("""INSERT INTO courses (id,slug,name,description,created_at,updated_at)
            VALUES (1,'legacy','Anterior','','2026-01-01','2026-01-01')""")
        c.exec_driver_sql("""INSERT INTO tags VALUES (1,'matemáticas','2026-01-01','2026-01-01')""")
        c.exec_driver_sql("INSERT INTO course_tags VALUES (1,1)")
        c.exec_driver_sql("""INSERT INTO documents
            (id,course_id,relative_path,material_type,language,content_hash,created_at,updated_at)
            VALUES (1,1,'input/apuntes/a.md','note','es','hash','2026-01-01','2026-01-01')""")
        c.exec_driver_sql("""INSERT INTO document_chunks
            (id,document_id,ordinal,heading_path,content,content_hash,created_at,updated_at)
            VALUES (1,1,0,'A','Contenido','hash','2026-01-01','2026-01-01')""")
        c.exec_driver_sql("""INSERT INTO questions
            (id,course_id,chunk_id,type,payload,status,created_at,updated_at)
            VALUES (?,1,1,'mcq',?,'active','2026-01-01','2026-01-01')""", (QID, json.dumps(PAYLOAD)))
        c.exec_driver_sql("""INSERT INTO question_states
            (question_id,stability,difficulty,due,state,reps,lapses,last_review)
            VALUES (?,9,4,'2026-01-09','review',1,0,'2026-01-02')""", (QID,))
        c.exec_driver_sql("""INSERT INTO review_logs VALUES (? ,?,'good',1,6000,'2026-01-02','2026-01-03')""", (RID,QID))
        c.exec_driver_sql("INSERT INTO vec_chunks(rowid,embedding) VALUES (1,?)", (vector,))
        c.exec_driver_sql("INSERT INTO vec_questions(question_id,embedding) VALUES (?,?)", (QID,vector))
    backup = tmp_path / f"backup-{revision}.db"
    with engine.connect() as c, sqlite3.connect(backup) as destination:
        c.connection.driver_connection.backup(destination)
    assert backup.exists()
    queries = [
        "SELECT id,slug,name FROM courses", "SELECT * FROM course_tags",
        "SELECT id,course_id,relative_path,content_hash FROM documents",
        "SELECT id,document_id,ordinal,content,content_hash FROM document_chunks",
        "SELECT id,course_id,chunk_id,payload,status FROM questions",
        "SELECT * FROM question_states", "SELECT id,question_id,rating,correct,elapsed_ms,reviewed_at,received_at FROM review_logs",
        "SELECT rowid,hex(embedding) FROM vec_chunks",
        "SELECT question_id,hex(embedding) FROM vec_questions",
    ]
    with engine.connect() as c:
        before = [c.exec_driver_sql(q).all() for q in queries]
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    with engine.connect() as c:
        assert [c.exec_driver_sql(q).all() for q in queries] == before
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert c.exec_driver_sql("SELECT vec_version()").scalar()
    # El backup también se abre con sqlite-vec y conserva el mismo contenido.
    backup_settings = settings.model_copy(update={"data_dir": tmp_path / "restored"})
    backup_settings.data_dir.mkdir()
    backup_settings.db_path.write_bytes(backup.read_bytes())
    restored = make_engine(backup_settings)
    with restored.connect() as c:
        assert [c.exec_driver_sql(q).all() for q in queries] == before
    restored.dispose()
    engine.dispose()
