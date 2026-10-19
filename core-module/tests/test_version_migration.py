"""0006 real: conservar artefactos y reversiones al añadir sus versiones."""

import hashlib
import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.content_versions_v1 import payload_hash
from app.db import make_engine
from app.main import create_app
from tests.conftest import FakeEmbedder, headers
from tests.test_integrity import PAYLOAD


def test_upgrade_0006_preserves_legacy_artifacts_and_dedup_reversal(settings, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "0006")
    engine = make_engine(settings)
    markdown = "# Anterior\nNotas conservadas."
    content_hash = hashlib.sha256(markdown.encode()).hexdigest()
    ids = ["00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"]
    with engine.begin() as c:
        c.exec_driver_sql("""INSERT INTO courses(id,slug,name,description,review_group_id,created_at,updated_at)
            VALUES (1,'grafos','Grafos','',1,'2026-01-01','2026-01-01')""")
        c.exec_driver_sql("""INSERT INTO documents(id,course_id,relative_path,material_type,language,content_hash,created_at,updated_at)
            VALUES (1,1,'input/apuntes/a.md','note','es',?,'2026-01-01','2026-01-01')""", (content_hash,))
        for question_id in ids:
            c.exec_driver_sql("""INSERT INTO questions(id,course_id,source_document_id,type,payload,status,created_at,updated_at)
                VALUES (?,1,1,'mcq',?,'active','2026-01-01','2026-01-01')""", (question_id, json.dumps(PAYLOAD)))
            c.exec_driver_sql("""INSERT INTO question_states(question_id,stability,difficulty,state,reps,lapses)
                VALUES (?,0,0,'new',0,0)""", (question_id,))
        c.exec_driver_sql("""INSERT INTO judge_decisions(id,kind,question_id,related_question_id,verdict,reasoning,reverted,created_at,updated_at)
            VALUES (1,'dedup',?,?,'dropped','Decisión previa',1,'2026-01-01','2026-01-01')""", (ids[1], ids[0]))
        c.exec_driver_sql("""INSERT INTO generated_artifacts(id,course_id,document_id,kind,relative_path,content,projection_dirty,created_at,updated_at)
            VALUES (1,1,1,'summary','output/summaries/1/summary.md','# Resumen anterior',0,'2026-01-01','2026-01-01')""")
        c.exec_driver_sql("""INSERT INTO jobs(id,type,course_id,payload,status,priority,attempts,created_at,updated_at)
            VALUES (1,'summarize_document',1,'{"document_id":1}','claimed',10,1,'2026-01-01','2026-01-01')""")
    source = settings.courses_dir / "grafos/input/apuntes/a.md"
    source.parent.mkdir(parents=True)
    source.write_text(markdown)
    command.upgrade(config, "head")
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT content,revision,last_job_id FROM generated_artifacts").one() == ("# Resumen anterior", 1, None)
        assert c.exec_driver_sql("SELECT question_content_hash,related_content_hash FROM judge_decisions").one() == (payload_hash(PAYLOAD), payload_hash(PAYLOAD))
        assert c.exec_driver_sql("SELECT COUNT(*) FROM question_states WHERE reps=0").scalar() == 2
        assert c.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    app = create_app(settings)
    fake = FakeEmbedder()
    fake.up = True
    fake.vectors[PAYLOAD["statement"]] = [1.0] + [0.0] * 1023
    app.state.embedder = fake
    with TestClient(app) as client:
        retry = client.post("/admin/embeddings/retry", headers=headers("admin"))
        assert retry.status_code == 200, retry.text
        assert retry.json()["embedded"] == 2
        assert retry.json()["suspended"] == 0
        old = client.post("/jobs/1/result", json={"worker_id": "fake", "result": {"text": "No sobrescribir"}}, headers=headers("worker"))
        assert old.status_code == 409
        new = client.post("/courses/grafos/documents/1/summarize", headers=headers("admin"))
        assert new.status_code == 200, new.text
        applied = client.post(f"/jobs/{new.json()['job_id']}/result", json={"worker_id": "fake", "result": {"text": "# Nuevo"}}, headers=headers("worker"))
        assert applied.status_code == 200, applied.text
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT content,revision FROM generated_artifacts").one() == ("# Nuevo", 2)
    app.state.engine.dispose()
    engine.dispose()
