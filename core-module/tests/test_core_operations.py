"""F5: operación real con roles, cobertura, archivos, vectores y fallos."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, text

from app.models import Course, Document, GeneratedArtifact, Job, Question, QuestionState, ReviewLog
from app.services import embeddings
from app.services.embeddings import EmbeddingClient
from app.services.dedup import insert_question_vector, insert_chunk_vector
from tests.conftest import headers, make_course
from tests.test_final_regressions import item, send, state_values
from tests.test_integrity import PAYLOAD, question_for, setup_document, upload
from datetime import datetime, timezone


def test_coverage_more_prioritizes_gaps_and_worker_payload_keeps_contract(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    response = client.get("/courses/grafos/coverage", headers=headers("review"))
    assert response.status_code == 200
    initial = response.json()
    assert initial["covered_chunks"] == 1
    assert initial["uncovered_chunks"] == len(document.chunks) - 1
    response = client.post(f"/courses/grafos/documents/{document.id}/generate-more?n=2", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["enqueued"] == 2
    jobs = session.scalars(select(Job).where(Job.type == "generate_chunk").order_by(Job.id)).all()
    assert all(job.chunk_id != question.chunk_id for job in jobs)
    assert all(job.payload["avoid"] == [PAYLOAD["statement"]] for job in jobs)
    assert all({"content", "heading_path", "language", "avoid", "background_before", "background_after"} == set(job.payload) for job in jobs)
    assert any(job.payload["background_before"] for job in jobs)
    again = client.post(f"/courses/grafos/documents/{document.id}/generate-more?n=3", headers=headers("admin"))
    assert again.json()["enqueued"] == 1
    assert client.post(f"/courses/grafos/documents/{document.id}/generate-more?n=0", headers=headers("admin")).status_code == 422
    assert client.post(f"/courses/grafos/documents/{document.id}/generate-more?n=101", headers=headers("admin")).status_code == 422
    client.post("/courses", json={"slug": "otra", "name": "Otra"}, headers=headers("admin"))
    assert client.post(f"/courses/otra/documents/{document.id}/generate-more", headers=headers("admin")).status_code == 404


def test_concurrent_manual_generation_never_duplicates_jobs(client, app, session, settings):
    document = setup_document(client, session, settings)
    from fastapi.testclient import TestClient
    def enqueue():
        with TestClient(app) as other:
            r = other.post("/generation", json={"document_ids": [document.id, document.id]}, headers=headers("admin"))
            assert r.status_code == 200, r.text
            return r.json()["enqueued"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda _: enqueue(), range(4)))
    assert sum(counts) == len(document.chunks)
    assert len(session.scalars(select(Job)).all()) == len(document.chunks)


@pytest.mark.parametrize("filename", ["../x.md", "/tmp/x.md", "a/../../x.md", "a\\x.md", "C:/x.md", "a//x.md", "x.txt", "a/./x.md"])
def test_bad_upload_paths_are_rejected_without_files(client, settings, filename):
    make_course(client)
    response = client.post("/courses/grafos/documents", files={"file": (filename, b"text")}, headers=headers("sync"))
    assert response.status_code == 422, response.text
    assert list((settings.courses_dir / "grafos/input").rglob("*.md")) == []


def test_nested_utf8_upload_limits_and_symlink_confinement(client, session, settings, tmp_path):
    make_course(client)
    response = client.post("/courses/grafos/documents", files={"file": ("nested/a.md", "Árbol\n".encode())}, headers=headers("sync"))
    assert response.status_code == 201
    assert (settings.courses_dir / "grafos/input/apuntes/nested/a.md").read_text() == "Árbol\n"
    response = client.post("/courses/grafos/documents", files={"file": ("bad.md", b"\xff")}, headers=headers("sync"))
    assert response.status_code == 422
    settings.max_upload_bytes = 3
    assert client.post("/courses/grafos/documents", files={"file": ("big.md", b"1234")}, headers=headers("sync")).status_code == 413
    outside = tmp_path / "outside"
    outside.mkdir()
    (settings.courses_dir / "grafos/input/apuntes/link").symlink_to(outside, target_is_directory=True)
    assert client.post("/courses/grafos/documents", files={"file": ("link/a.md", b"ok")}, headers=headers("sync")).status_code == 422
    assert list(outside.iterdir()) == []


def test_rescan_cannot_read_external_symlink_and_metadata_is_manual(client, session, settings, tmp_path):
    make_course(client)
    outside = tmp_path / "external.md"
    outside.write_text("# Outside\nSecret")
    target = settings.courses_dir / "grafos/input/apuntes/external.md"
    target.symlink_to(outside)
    assert client.post("/admin/rescan", headers=headers("admin")).status_code == 422
    assert session.scalars(select(Document)).all() == []
    target.unlink()
    meta = settings.courses_dir / "grafos/course.yaml"
    meta.write_text("name: Grafos editado\ndescription: Manual\n")
    assert client.get("/courses/grafos", headers=headers("review")).json()["name"] == "Grafos"
    assert client.post("/admin/rescan", headers=headers("admin")).status_code == 200
    assert client.get("/courses/grafos", headers=headers("review")).json()["name"] == "Grafos editado"
    meta.unlink()
    client.post("/admin/rescan", headers=headers("admin"))
    assert client.get("/courses/grafos", headers=headers("review")).json()["name"] == "Grafos editado"


def test_courses_tags_crud_and_safe_empty_course_delete(client, session, settings):
    course = make_course(client)
    response = client.put("/courses/grafos", json={"name": "Nuevo", "description": "Texto", "tags": ["math", "math"]}, headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["tags"] == ["math"]
    tag = client.get("/tags", headers=headers("review")).json()["tags"][-1]
    assert client.put(f"/tags/{tag['id']}", json={"name": "matemáticas"}, headers=headers("admin")).status_code == 200
    assert client.get("/courses/grafos", headers=headers("review")).json()["tags"] == ["matemáticas"]
    assert client.post("/tags", json={"name": "matemáticas"}, headers=headers("admin")).status_code == 409
    assert client.delete(f"/tags/{tag['id']}", headers=headers("admin")).status_code == 200
    assert client.get("/courses/grafos", headers=headers("review")).json()["tags"] == []
    deleted = client.delete("/courses/grafos", headers=headers("admin"))
    assert deleted.status_code == 200, deleted.text
    assert (settings.data_dir / deleted.json()["archived"] / "course.yaml").exists()
    assert client.get("/courses/grafos", headers=headers("review")).status_code == 404
    client.post("/admin/rescan", headers=headers("admin"))
    assert client.get("/courses", headers=headers("review")).json()["courses"] == []


def test_course_delete_preserves_documents_and_unindexed_files(client, session, settings):
    document = setup_document(client, session, settings)
    assert client.delete("/courses/grafos", headers=headers("admin")).status_code == 409
    assert session.get(Document, document.id) is not None
    client.post("/courses", json={"slug": "extra", "name": "Extra"}, headers=headers("admin"))
    (settings.courses_dir / "extra/input/apuntes/copied.md").write_text("No indexado")
    assert client.delete("/courses/extra", headers=headers("admin")).status_code == 409


def test_summary_scratchpad_jobs_claim_result_and_repair_status(client, session, settings):
    document = setup_document(client, session, settings)
    response = client.post(f"/courses/grafos/documents/{document.id}/summarize", headers=headers("admin"))
    assert response.status_code == 200, response.text
    job = client.post("/jobs/claim", json={"worker_id": "fake"}, headers=headers("worker")).json()["job"]
    assert job["id"] == response.json()["job_id"]
    assert {"content", "content_hash", "document_id", "language", "base_revision"} == set(job["payload"])
    assert client.post(f"/jobs/{job['id']}/result", json={"worker_id": "fake", "result": {"markdown": "# Resumen"}}, headers=headers("worker")).status_code == 200
    scratch = client.post("/courses/grafos/scratchpad", headers=headers("admin")).json()
    job = client.post("/jobs/claim", json={"worker_id": "fake"}, headers=headers("worker")).json()["job"]
    assert job["id"] == scratch["job_id"]
    assert job["payload"]["summaries"] == [{"document_id": document.id, "content": "# Resumen"}]
    assert client.post(f"/jobs/{job['id']}/result", json={"worker_id": "fake", "result": {"text": "# Memoria"}}, headers=headers("worker")).status_code == 200
    assert (settings.courses_dir / "grafos/output/scratchpad/course.md").read_text() == "# Memoria"
    assert client.get("/admin/integrity/artifacts", headers=headers("admin")).json()["pending_count"] == 0
    assert client.post("/admin/integrity/artifacts/repair", headers=headers("admin")).json() == {"projected": 0, "failed": 0}


def test_manual_status_and_delete_keep_history_and_vectors(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    vector = [1.0] + [0.0] * 1023
    insert_question_vector(session, question.id, vector)
    session.commit()
    send(client, [item(question.id, datetime.now(timezone.utc))])
    before = state_values(session, question.id)
    assert client.put(f"/admin/questions/{question.id}/status", json={"status": "suspended"}, headers=headers("admin")).status_code == 200
    session.expire_all()
    assert session.execute(text("SELECT COUNT(*) FROM vec_questions WHERE question_id=:id"), {"id": question.id}).scalar() == 0
    assert session.get(Question, question.id).embedded_at is None
    assert client.put(f"/admin/questions/{question.id}/status", json={"status": "active"}, headers=headers("admin")).status_code == 200
    assert state_values(session, question.id) == before
    assert client.delete(f"/admin/questions/{question.id}", headers=headers("admin")).status_code == 409
    assert len(session.scalars(select(ReviewLog)).all()) == 1
    unreviewed = question_for(session, document)
    unreviewed_id = unreviewed.id
    insert_question_vector(session, unreviewed_id, vector)
    session.commit()
    assert client.delete(f"/admin/questions/{unreviewed_id}", headers=headers("admin")).status_code == 200
    session.expire_all()
    assert session.get(Question, unreviewed_id) is None
    assert session.execute(text("SELECT COUNT(*) FROM vec_questions WHERE question_id=:id"), {"id": unreviewed_id}).scalar() == 0


def test_deferred_embeddings_off_then_on_preserve_reviews_and_dedup(client, session, settings, embedder):
    document = setup_document(client, session, settings)
    first, second = [question_for(session, document) for _ in range(2)]
    send(client, [item(second.id, datetime.now(timezone.utc))])
    before = state_values(session, second.id)
    response = client.post("/admin/embeddings/retry", headers=headers("admin"))
    assert response.json()["pending"] == 2
    embedder.up = True
    embedder.vectors[PAYLOAD["statement"]] = [1.0] + [0.0] * 1023
    result = client.post("/admin/embeddings/retry", headers=headers("admin"))
    assert result.status_code == 200, result.text
    assert result.json()["embedded"] == result.json()["suspended"] == 1
    assert state_values(session, second.id) == before
    assert len(session.scalars(select(ReviewLog)).all()) == 1
    assert client.post("/admin/embeddings/retry", headers=headers("admin")).json()["embedded"] == 0


@pytest.mark.parametrize("bad", [None, {}, [], [[1, 0, 0]], [[0, 0]], [[True, 0]], [[1, 0], [0, 1]], [[float("nan"), 1]]])
def test_malformed_http_embeddings_are_deferred(settings, monkeypatch, bad):
    settings.embedding_dim = 2
    def response(*args, **kwargs):
        return httpx.Response(200, json={"embeddings": bad}, request=httpx.Request("POST", "http://test"))
    if bad and isinstance(bad, list) and isinstance(bad[0], list) and any(isinstance(v, float) and v != v for v in bad[0]):
        def response(*args, **kwargs):
            return httpx.Response(200, content=b'{"embeddings":[[NaN,1]]}', request=httpx.Request("POST", "http://test"))
    monkeypatch.setattr(embeddings.httpx, "post", response)
    assert EmbeddingClient(settings).embed(["text"]) is None


@pytest.mark.parametrize("role", ["review", "sync", "worker"])
def test_operations_admin_roles(client, role):
    h = headers(role)
    for path in ("/admin/embeddings/retry", "/admin/integrity/artifacts/repair", "/courses/grafos/scratchpad"):
        assert client.post(path, headers=h).status_code == 403
    assert client.post("/tags", json={"name": "No"}, headers=h).status_code == 403
