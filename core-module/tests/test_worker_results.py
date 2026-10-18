"""Atomicidad y compatibilidad del resultado del worker en C2."""

import pytest
from sqlalchemy import select, text

from app.models import Job, JudgeDecision, Question, QuestionState
from app.services.projection import projection_path
from tests.conftest import headers
from tests.test_integrity import PAYLOAD, setup_document


@pytest.mark.parametrize("invalid", [None, "no es un objeto", {"answer": "sin enunciado"},
                                   {**PAYLOAD, "distractors": ["Pila", "Pila", "Pila"]}])
def test_invalid_batch_has_no_rows_vectors_or_projection(client, session, settings, embedder, invalid):
    document = setup_document(client, session, settings)
    settings.judge_qa_sampling = 1.0
    embedder.up = True
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
    response = client.post(f"/jobs/{job['id']}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD, invalid]},
    })
    assert response.status_code == 422, response.text
    session.expire_all()
    assert list(session.scalars(select(Question))) == []
    assert list(session.scalars(select(QuestionState))) == []
    assert list(session.scalars(select(JudgeDecision))) == []
    assert session.scalar(text("SELECT COUNT(*) FROM vec_questions")) == 0
    assert session.scalars(select(Job).where(Job.type.like("judge_%"))).first() is None
    stored_job = session.get(Job, job["id"])
    assert stored_job.status == "failed" and stored_job.attempts == 1
    assert stored_job.error.startswith("resultado inválido:")
    assert not projection_path(document, settings).exists()


def test_validation_precedes_embedding_work(client, session, settings, embedder, monkeypatch):
    document = setup_document(client, session, settings)
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
    calls = []
    original = embedder.embed
    def count_calls(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)
    monkeypatch.setattr(embedder, "embed", count_calls)
    response = client.post(f"/jobs/{job['id']}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD, {"answer": "inválida"}]},
    })
    assert response.status_code == 422
    assert calls == [], "No se debe vectorizar una tanda antes de validarla completa"


def test_corrected_result_can_retry_same_job_without_consuming_attempt(client, session, settings):
    document = setup_document(client, session, settings)
    settings.judge_qa_sampling = 0.0
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
    endpoint = f"/jobs/{job['id']}/result"
    bad = client.post(endpoint, headers=headers("worker"), json={"worker_id": "w", "result": {"questions": [None]}})
    assert bad.status_code == 422
    good_body = {"worker_id": "w", "result": {"questions": [PAYLOAD]}}
    good = client.post(endpoint, headers=headers("worker"), json=good_body)
    assert good.status_code == 200, good.text
    assert client.post(endpoint, headers=headers("worker"), json=good_body).json() == {"status": "already_done"}
    session.expire_all()
    stored_job = session.get(Job, job["id"])
    assert stored_job.status == "done" and stored_job.attempts == 1 and stored_job.error is None
    assert len(session.scalars(select(Question)).all()) == 1
    assert len(session.scalars(select(QuestionState)).all()) == 1
