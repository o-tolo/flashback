"""F6: flujo completo sin GPU/Internet, concurrencia y traslado de DATA_DIR."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.main import create_app
from app.models import DocumentChunk, Job, Question, ReviewLog, SyncMeta
from app.scheduler.base import CardState
from app.services import embeddings, mobile_sync, planning, stats
from app.services.embeddings import EmbeddingClient
from app.services.projection import projection_path
from tests.conftest import TOKENS, headers, make_course
from tests.test_final_regressions import item, state_values
from tests.test_integrity import PAYLOAD, setup_document, upload
from tests.test_judges import judge, revert
from tests.test_mobile_sync import Replica, download, reconcile


RESULTS = Path(__file__).resolve().parents[1] / "docs/test-results"
NOTE = "# Estable\n\nAlpha.\n\n# Variable\n\nBeta.\n"
NOW = datetime(2026, 3, 30, 10, tzinfo=timezone.utc)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("outage", ["connection", "timeout", "http500"])
def test_complete_core_to_offline_mobile_and_back(
    client, app, session, settings, embedder, monkeypatch, tmp_path, outage,
):
    for service in (planning, stats, mobile_sync):
        monkeypatch.setattr(service, "datetime", Clock)
    settings.judge_qa_sampling = 0
    settings.daily_review_goal = 2
    requests = []

    def offline(url, **kwargs):
        requests.append((url, kwargs["json"]))
        request = httpx.Request("POST", url)
        if outage == "connection":
            raise httpx.ConnectError("GPU apagada", request=request)
        if outage == "timeout":
            raise httpx.ReadTimeout("GPU sin respuesta", request=request)
        return httpx.Response(500, request=request)

    monkeypatch.setattr(embeddings.httpx, "post", offline)
    app.state.embedder = EmbeddingClient(settings)
    document = setup_document(client, session, settings, content=NOTE)
    document_id = document.id
    chunks = list(session.scalars(select(DocumentChunk).where(
        DocumentChunk.document_id == document_id).order_by(DocumentChunk.ordinal)))
    assert len(chunks) == 2
    assert session.scalars(select(Job)).all() == []  # ingest nunca genera por sí solo
    assert ok(client.post("/generation", json={"document_ids": [document_id]},
                          headers=headers("admin")))["enqueued"] == 2
    generated, claims, results = [], [], []
    for number in range(2):
        job = ok(client.post("/jobs/claim", json={"worker_id": "fake-e2e"},
                             headers=headers("worker")))["job"]
        assert job["type"] == "generate_chunk"
        payload = {**PAYLOAD, "statement": f"Pregunta {number}: {job['payload']['heading_path']}"}
        result = ok(client.post(f"/jobs/{job['id']}/result", headers=headers("worker"),
                                json={"worker_id": "fake-e2e", "result": {"questions": [payload]}}))
        generated.extend(result["outcome"]["created"])
        claims.append(job)
        results.append(result)
    assert requests and all(q.embedded_at is None for q in session.scalars(select(Question)))
    questions = {q.chunk_id: q for q in session.scalars(select(Question))}
    stable, variable = questions[chunks[0].id], questions[chunks[1].id]
    stable_id, variable_id = stable.id, variable.id
    assert set(generated) == {stable_id, variable_id}
    assert all(state_values(session, qid)["state"] == "new" for qid in generated)
    assert projection_path(document, settings).exists()

    replica = Replica()
    cursor, initial_pages = download(client, replica, "bootstrap", limit=1)
    assert len(initial_pages) >= 4 and all(("question", qid) in replica.data for qid in generated)
    older = item(stable_id, NOW - timedelta(minutes=20), correct=True)
    newer = item(stable_id, NOW - timedelta(minutes=10), correct=False)
    submitted = [newer, older, newer]
    review_response = ok(client.post("/reviews", json={"reviews": submitted}, headers=headers("review")))
    assert [o["status"] for o in review_response["outcomes"]] == ["applied", "applied", "duplicate"]
    expected = CardState()
    logs = list(session.scalars(select(ReviewLog).order_by(ReviewLog.reviewed_at, ReviewLog.id)))
    assert len(logs) == 2
    for log in logs:
        rating = {"again": 1, "hard": 2, "good": 3, "easy": 4}[log.rating]
        expected = app.state.scheduler.schedule(expected, rating, log.reviewed_at)
    assert state_values(session, stable_id) == asdict(expected)
    before = state_values(session, stable_id)
    cursor, review_pages = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("question", stable_id)]["state"]["reps"] == 2

    upload(client, NOTE.replace("Beta.", "Beta corregido."))
    cursor, edit_pages = reconcile(client, session, settings, replica, cursor)
    assert ("question", stable_id) in replica.data and ("question", variable_id) not in replica.data
    assert any(r["deleted"] and r["id"] == variable_id for p in edit_pages for r in p["records"])
    assert state_values(session, stable_id) == before
    assert session.get(Question, stable_id).chunk_id == chunks[0].id
    upload(client, NOTE)
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", variable_id) in replica.data

    decision = judge(client, session, session.get(Question, stable_id))
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", stable_id) not in replica.data
    assert client.put(f"/admin/questions/{stable_id}/status", json={"status": "active"},
                      headers=headers("admin")).status_code == 409
    assert revert(client, decision.id).status_code == 200
    for status in ("suspended", "active"):
        ok(client.put(f"/admin/questions/{stable_id}/status", json={"status": status}, headers=headers("admin")))
        cursor, _ = reconcile(client, session, settings, replica, cursor)
        assert (("question", stable_id) in replica.data) == (status == "active")
        assert state_values(session, stable_id) == before

    # Recuperar embeddings usa los pendientes existentes, sin regenerar preguntas.
    embedder.up = True
    for index, question in enumerate((stable, variable)):
        embedder.vectors[question.payload["statement"]] = [float(i == index) for i in range(1024)]
    app.state.embedder = embedder
    assert ok(client.post("/admin/embeddings/retry", headers=headers("admin")))["embedded"] == 2
    assert ok(client.post("/admin/rescan", headers=headers("admin")))["documents_gone"] == 0
    assert session.execute(text("SELECT count(*) FROM vec_questions")).scalar_one() == 2
    assert session.execute(text("SELECT count(*) FROM vec_chunks")).scalar_one() == 2
    assert state_values(session, stable_id) == before

    group = ok(client.post("/review-groups", json={"name": "Principal", "weight": 2, "enabled": True},
                           headers=headers("admin")), 201)
    ok(client.put("/courses/grafos/review-group", json={"group_id": group["id"]}, headers=headers("admin")))
    plan = ok(client.get("/questions/due", headers=headers("review")))
    assert {q["id"] for q in plan["questions"]} == {stable_id, variable_id}
    assert plan["questions"][0]["id"] == stable_id  # vencidas antes de nuevas
    assert all(q["group_id"] == group["id"] and len(q["options"]) == 4 for q in plan["questions"])
    overview = ok(client.get("/stats/overview", headers=headers("review")))
    streak = ok(client.get("/stats/streak", headers=headers("review")))
    assert overview["global"]["reviewable"] == overview["global"]["reviews_today"] == 2
    assert overview["global"]["coverage"]["ratio"] == 1
    assert overview["daily_usage"]["new_answered_today"] == 1
    assert streak["streak"] == streak["active_days_streak"] == 1
    assert streak["today_reviews"] == 2 and streak["goal_met_today"]
    cursor, final_pages = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("course", str(document.course_id))]["review_group_id"] == group["id"]

    # El archivo de documentación contiene exclusivamente peticiones/respuestas ejecutadas.
    if outage == "connection":
        examples = {"bootstrap_pages": initial_pages, "review_request": {"reviews": submitted},
                    "review_response": review_response, "review_changes": review_pages,
                    "suspension_changes": edit_pages, "final_changes": final_pages,
                    "worker_claims": claims, "worker_results": results,
                    "due": plan, "overview": overview, "streak": streak}
        encoded = json.dumps(examples, ensure_ascii=False, indent=2)
        assert all(secret not in encoded for secret in (*TOKENS, str(settings.data_dir),
                   session.get(SyncMeta, 1).secret))
        RESULTS.mkdir(parents=True, exist_ok=True)
        (RESULTS / "mobile-api-examples.json").write_text(encoded + "\n", encoding="utf-8")

    # Backup consistente + copia de archivos; nuevo directorio, nuevo proceso y nueva época.
    session.rollback()
    app.state.engine.dispose()
    restored_settings = settings.model_copy(update={"data_dir": tmp_path / "restored"})
    shutil.copytree(settings.data_dir, restored_settings.data_dir,
                    ignore=shutil.ignore_patterns("bitacora.db", "bitacora.db-wal", "bitacora.db-shm"))
    with sqlite3.connect(settings.db_path) as source, sqlite3.connect(restored_settings.db_path) as target:
        source.backup(target)
        target.execute("UPDATE sync_meta SET epoch=?,secret=? WHERE id=1", (str(uuid4()), secrets.token_hex(32)))
    restored = create_app(restored_settings)
    with TestClient(restored) as restarted, restored.state.session_factory() as restored_session:
        invalid = restarted.get("/sync/changes", params={"cursor": cursor}, headers=headers("review"))
        assert invalid.status_code in (400, 410) and invalid.json()["detail"]["bootstrap_required"]
        assert [o["status"] for o in ok(restarted.post("/reviews", json={"reviews": submitted},
                  headers=headers("review")))["outcomes"]] == ["duplicate"] * 3
        copied = Replica()
        copied_cursor, _ = download(restarted, copied, "bootstrap", limit=1)
        reconcile(restarted, restored_session, restored_settings, copied, copied_cursor)
        assert copied.data == replica.data
        assert state_values(restored_session, stable_id) == before
        assert (restored_settings.courses_dir / "grafos" / document.relative_path).read_text() == NOTE
        assert projection_path(document, restored_settings).read_bytes() == projection_path(document, settings).read_bytes()
        assert restored_session.execute(text("PRAGMA foreign_key_check")).all() == []
        assert restored_session.execute(text("PRAGMA integrity_check")).scalar_one() == "ok"
        assert restored_session.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
        assert restored_session.execute(text("SELECT vec_version()")).scalar_one()
        assert restored_session.execute(text("SELECT count(*) FROM vec_questions")).scalar_one() == 2
        assert restored_session.execute(text("SELECT count(*) FROM vec_chunks")).scalar_one() == 2
    restored.state.engine.dispose()


def test_simultaneous_workers_claim_each_job_once(client, app, session):
    course = make_course(client)
    session.add_all(Job(type="summarize_document", course_id=course["id"], payload={}) for _ in range(8))
    session.commit()

    def claim(number):
        with TestClient(app) as other:
            return ok(other.post("/jobs/claim", json={"worker_id": f"parallel-{number}"},
                                 headers=headers("worker")))["job"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = list(pool.map(claim, range(16)))
    accepted = [job for job in claims if job is not None]
    assert len(accepted) == len({job["id"] for job in accepted}) == 8
    session.expire_all()
    assert all(job.status == "claimed" and job.attempts == 1 for job in session.scalars(select(Job)))


def test_effective_openapi_describes_authenticated_mobile_contract(client):
    assert client.get("/openapi.json").status_code == 401
    schema = ok(client.get("/openapi.json", headers=headers("review")))
    assert schema["components"]["securitySchemes"]["DeviceToken"] == {
        "type": "apiKey", "in": "header", "name": "X-Device-Token",
        "description": "Token de devices.conf; el rol limita las operaciones. Admin admite todos los roles.",
    }
    assert schema["security"] == [{"DeviceToken": []}]
    assert schema["paths"]["/health"]["get"]["security"] == []
    expected = {"/reviews": ("post", "ReviewResponse"), "/sync/bootstrap": ("get", "SyncPage"),
                "/sync/changes": ("get", "SyncPage"), "/questions/due": ("get", "DueResponse"),
                "/stats/overview": ("get", "OverviewResponse"), "/stats/streak": ("get", "StreakResponse")}
    for path, (method, name) in expected.items():
        operation = schema["paths"][path][method]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/" + name)
        assert {"401", "403"} <= operation["responses"].keys()
    assert schema["components"]["schemas"]["ReviewItem"]["properties"]["reviewed_at"]["format"] == "date-time"
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "core-openapi.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
