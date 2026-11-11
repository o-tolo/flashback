"""Trabajo improve_explanation: una pregunta, una explicación nueva, sin tocar nada más."""
import json

from sqlalchemy import select

from flashback_core.models import Job, Question, SyncChange
from flashback_core.services.explanations import enqueue_course_improvements, enqueue_explanation_improvement
from tests.conftest import headers
from tests.helpers import question_for, setup_document

GOOD = ("BFS recorre el grafo por niveles: visita primero todos los vecinos de un nodo antes de bajar al siguiente nivel. "
        "Para lograrlo debe atender los nodos en el mismo orden en que los descubre, justo lo que hace una estructura FIFO, "
        "mientras que una pila lo haría en profundidad.")


def jobs(session):
    return list(session.scalars(select(Job).where(Job.type == "improve_explanation").order_by(Job.id)))


def claim(client):
    client.put("/admin/queue", json={"mode": "drain"}, headers=headers("admin"))
    body = client.post("/jobs/claim", headers=headers("worker"), json={"worker_id": "fake", "profiles": ["generate"],
                       "job_types": ["improve_explanation"], "capabilities": {"json_schema": True}}).json()
    assert body["job"] is not None, body
    return body["job"]


def send(client, job_id, explanation):
    return client.post(f"/jobs/{job_id}/result", headers=headers("worker"),
                       json={"worker_id": "fake", "output": {"explanation": explanation, "journal_entry": "Explicación mejorada."},
                             "run": {"backend": "fake", "model": "m"}})


def test_job_carries_question_fragment_and_current_explanation(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    job = enqueue_explanation_improvement(session, question, settings, priority=10)
    session.commit()
    assert job.type == "improve_explanation" and job.priority == 10 and job.profile == "generate"
    payload = job.payload
    assert payload["question_id"] == question.id and payload["explanation"] == "FIFO."
    assert payload["statement"] == question.payload["statement"] and payload["content"] == document.chunks[0].content


def test_no_duplicate_while_pending_or_running(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    assert enqueue_explanation_improvement(session, question, settings, priority=10) is not None
    session.commit()
    assert enqueue_explanation_improvement(session, question, settings, priority=10) is None
    assert len(jobs(session)) == 1


def test_course_wide_enqueue_skips_inactive_questions_and_uses_bulk_priority(client, session, settings):
    document = setup_document(client, session, settings)
    active, pending, retired = (question_for(session, document) for _ in range(3))
    pending.status, retired.status = "pending_verification", "retired"
    session.commit()
    ids = enqueue_course_improvements(session, settings)
    session.commit()
    assert len(ids) == 2 and {j.payload["question_id"] for j in jobs(session)} == {active.id, pending.id}
    assert {j.priority for j in jobs(session)} == {settings.priority_bulk}
    assert enqueue_course_improvements(session, settings) == []  # sin duplicados


def test_result_updates_only_the_explanation_and_syncs_it(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    question_id, before_version = question.id, question.payload_version
    enqueue_explanation_improvement(session, question, settings, priority=10)
    session.commit()
    job = claim(client)
    response = send(client, job["job_id"], GOOD)
    assert response.status_code == 200, response.text
    session.expire_all()
    updated = session.get(Question, question_id)
    assert updated.payload["explanation"] == GOOD and updated.payload["answer"] == "Cola"
    assert updated.status == "active" and updated.payload_version == before_version + 1
    changes = session.scalars(select(SyncChange).where(SyncChange.entity == "question", SyncChange.entity_id == question_id)).all()
    assert any(c.operation == "upsert" and GOOD in json.dumps(c.payload, ensure_ascii=False) for c in changes)


def test_weak_result_is_rejected_with_feedback(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    enqueue_explanation_improvement(session, question, settings, priority=10)
    session.commit()
    job = claim(client)
    for text, code in (("Cola FIFO.", "V3"), ("La cola es la estructura que usa BFS y la cola usa BFS siempre. " * 4, "V7")):
        response = send(client, job["job_id"], text)
        assert response.status_code == 422 and any(code in error for error in response.json()["error"]["details"]["errors"]), response.text
    session.expire_all()
    assert session.get(Question, question.id).payload["explanation"] == "FIFO."


def test_result_for_a_vanished_question_is_a_conflict(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    enqueue_explanation_improvement(session, question, settings, priority=10)
    session.commit()
    job = claim(client)
    question.status = "retired"
    session.commit()
    assert send(client, job["job_id"], GOOD).status_code == 409
