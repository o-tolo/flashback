"""Regresiones de integridad detectadas por la revisión independiente F5."""

from datetime import datetime, timezone

from sqlalchemy import select
import pytest

from app.models import GeneratedArtifact, Job, JudgeDecision, Question
from tests.conftest import headers
from tests.test_final_regressions import item, send, state_values
from tests.test_integrity import PAYLOAD, question_for, setup_document
from tests.test_integrity import write_projection
from app.services.projection import projection_path


def result(client, job_id, content):
    return client.post(f"/jobs/{job_id}/result", json={"worker_id": "fake", "result": {"markdown": content}}, headers=headers("worker"))


def test_late_scratchpad_cannot_overwrite_newer_sources(client, session, settings):
    document = setup_document(client, session, settings)
    old = client.post("/courses/grafos/scratchpad", headers=headers("admin")).json()["job_id"]
    summary = client.post(f"/courses/grafos/documents/{document.id}/summarize", headers=headers("admin")).json()["job_id"]
    assert result(client, summary, "# Fuente nueva").status_code == 200
    new = client.post("/courses/grafos/scratchpad", headers=headers("admin")).json()["job_id"]
    assert result(client, new, "# Memoria actual").status_code == 200
    assert result(client, old, "# Memoria obsoleta").status_code == 409
    session.expire_all()
    assert session.scalar(select(GeneratedArtifact).where(GeneratedArtifact.kind == "scratchpad")).content == "# Memoria actual"
    assert (settings.courses_dir / "grafos/output/scratchpad/course.md").read_text() == "# Memoria actual"


def test_deferred_dedup_respects_reverted_pair_and_content(client, session, settings, embedder):
    document = setup_document(client, session, settings)
    first, second = [question_for(session, document) for _ in range(2)]
    send(client, [item(second.id, datetime.now(timezone.utc))])
    expected = state_values(session, second.id)
    embedder.up = True
    embedder.vectors[PAYLOAD["statement"]] = [1.0] + [0.0] * 1023
    assert client.post("/admin/embeddings/retry", headers=headers("admin")).json()["suspended"] == 1
    session.expire_all()
    decision = session.scalar(select(JudgeDecision).where(JudgeDecision.question_id == second.id))
    assert decision.related_question_id == first.id
    reverted = client.post(f"/admin/judge-decisions/{decision.id}/revert", headers=headers("admin"))
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["question_status"] == "active"
    retried = client.post("/admin/embeddings/retry", headers=headers("admin"))
    assert retried.status_code == 200
    assert retried.json()["suspended"] == 0
    session.expire_all()
    assert session.get(Question, second.id).status == "active"
    assert state_values(session, second.id) == expected
    assert len(session.scalars(select(JudgeDecision)).all()) == 1


def test_delete_invalidates_related_question_reference_in_jobs(client, session, settings):
    document = setup_document(client, session, settings)
    remaining, removed = [question_for(session, document) for _ in range(2)]
    removed_id = removed.id
    job = Job(type="judge_dedup", course_id=document.course_id,
              payload={"question_id": remaining.id, "related_question_id": removed_id})
    session.add(job)
    session.commit()
    assert client.delete(f"/admin/questions/{removed_id}", headers=headers("admin")).status_code == 200
    response = client.post(f"/jobs/{job.id}/result", json={"worker_id": "fake", "result": {"verdict": "duplicate"}}, headers=headers("worker"))
    assert response.status_code == 409
    session.expire_all()
    assert session.get(Question, remaining.id).status == "active"
    assert session.get(Job, job.id).invalidated_at is not None
    assert session.scalars(select(JudgeDecision)).all() == []


@pytest.mark.parametrize("edited_index", [0, 1])
def test_reverted_dedup_exemption_expires_when_either_payload_changes(client, session, settings, embedder, edited_index):
    document = setup_document(client, session, settings)
    questions = [question_for(session, document) for _ in range(2)]
    embedder.up = True
    vector = [1.0] + [0.0] * 1023
    embedder.vectors[PAYLOAD["statement"]] = vector
    client.post("/admin/embeddings/retry", headers=headers("admin"))
    decision = session.scalar(select(JudgeDecision))
    assert client.post(f"/admin/judge-decisions/{decision.id}/revert", headers=headers("admin")).status_code == 200
    assert client.post("/admin/embeddings/retry", headers=headers("admin")).json()["suspended"] == 0
    blocks = [{"id": q.id, **PAYLOAD} for q in questions]
    blocks[edited_index]["statement"] += " (contenido revisado)"
    embedder.vectors[blocks[edited_index]["statement"]] = vector
    write_projection(projection_path(document, settings), document, blocks)
    synced = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert synced.status_code == 200, synced.text
    assert synced.json()["updated"] == 1
    retried = client.post("/admin/embeddings/retry", headers=headers("admin"))
    assert retried.status_code == 200, retried.text
    assert retried.json()["suspended"] == 1
