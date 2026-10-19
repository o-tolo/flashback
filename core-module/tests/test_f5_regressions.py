"""Fallos de operación reproducidos antes de F5."""

from pathlib import Path

from sqlalchemy import select

from app.models import Course, Job, Question
from app.services.dedup import check_duplicate, insert_question_vector
from tests.conftest import headers, make_course
from tests.test_dedup import _unit, _vec_cos
from tests.test_integrity import PAYLOAD, setup_document


def test_sync_role_can_upload_markdown(client):
    make_course(client)
    response = client.post("/courses/grafos/documents", files={"file": ("sync.md", b"# Manual\nTexto.")}, headers=headers("sync"))
    assert response.status_code == 201, response.text


def test_unsafe_slug_is_rejected(client, settings):
    response = client.post("/courses", json={"slug": "../escape", "name": "No"}, headers=headers("admin"))
    assert response.status_code == 422, response.text
    assert not (settings.data_dir / "escape").exists()


def test_upload_cannot_escape_course_input(client, session, settings):
    make_course(client)
    response = client.post("/courses/grafos/documents", files={"file": ("../../../../../escaped.md", b"Texto")}, headers=headers("admin"))
    assert response.status_code == 422, response.text
    assert not (settings.data_dir.parent / "escaped.md").exists()


def test_repeated_document_id_does_not_duplicate_pending_jobs(client, session, settings):
    document = setup_document(client, session, settings)
    response = client.post("/generation", json={"document_ids": [document.id, document.id]}, headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["enqueued"] == len(document.chunks)
    assert len(session.scalars(select(Job).where(Job.type == "generate_chunk")).all()) == len(document.chunks)


def test_static_worker_result_materializes_markdown(client, session, settings):
    document = setup_document(client, session, settings)
    job = Job(type="summarize_document", course_id=document.course_id, payload={"document_id": document.id})
    session.add(job)
    session.commit()
    response = client.post(f"/jobs/{job.id}/result", json={"worker_id": "fake", "result": {"markdown": "# Resumen\nContenido generado."}}, headers=headers("worker"))
    assert response.status_code == 200, response.text
    path = settings.courses_dir / "grafos/output/summaries" / str(document.id) / "summary.md"
    assert path.read_text() == "# Resumen\nContenido generado."


def test_dedup_cannot_lose_own_course_behind_other_courses_knn(client, session, settings, embedder):
    course = make_course(client)
    other = Course(slug="other", name="Otra")
    session.add(other)
    session.flush()
    for index in range(21):
        question = Question(course_id=other.id, payload={**PAYLOAD, "statement": f"Otra {index}"})
        session.add(question)
        session.flush()
        insert_question_vector(session, question.id, _unit(1024, 0))
    own = Question(course_id=course["id"], payload=dict(PAYLOAD))
    session.add(own)
    session.flush()
    insert_question_vector(session, own.id, _vec_cos(0.95))
    session.commit()
    embedder.up = True
    embedder.vectors["candidate"] = _unit(1024, 0)
    verdict = check_duplicate(session, "candidate", course["id"], settings, embedder)
    assert verdict.action == "drop"
    assert verdict.related_question_id == own.id
