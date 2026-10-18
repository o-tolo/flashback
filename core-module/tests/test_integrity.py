"""Regresiones C0/C1: estado, procedencia y sincronización ejecutables."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
import yaml
from sqlalchemy import select, text

from app.models import Document, DocumentChunk, Job, Question, QuestionState, ReviewLog
from app.services.projection import project_document_questions, projection_path
from tests.conftest import headers, make_course


PAYLOAD = {
    "statement": "¿Qué estructura usa BFS?", "answer": "Cola",
    "distractors": ["Pila", "Montículo", "Árbol"], "explanation": "FIFO.",
}
MARKDOWN = "# A\n\nAlpha.\n\n# B\n\nBeta.\n\n# C\n\nGamma.\n"


def upload(client, content=MARKDOWN, filename="apuntes.md"):
    response = client.post(
        "/courses/grafos/documents",
        files={"file": (filename, content.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    assert response.status_code == 201, response.text
    return response.json()


def setup_document(client, session, settings, content=MARKDOWN, filename="apuntes.md"):
    settings.chunk_min_tokens = 0
    if not session.scalars(select(Document)).first():
        make_course(client)
    data = upload(client, content, filename)
    return session.get(Document, data["id"])


def question_for(session, document, chunk=None):
    question = Question(
        course_id=document.course_id, chunk_id=(chunk or document.chunks[0]).id,
        payload=dict(PAYLOAD),
    )
    session.add(question)
    session.flush()
    session.add(QuestionState(question_id=question.id))
    session.commit()
    return question


def review(client, question_id):
    response = client.post("/reviews", headers=headers("review"), json={"reviews": [{
        "id": str(uuid4()), "question_id": question_id, "correct": True,
        "elapsed_ms": 6000, "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }]})
    assert response.status_code == 200, response.text
    assert response.json()["outcomes"][0]["status"] == "applied"


def write_projection(path, document, blocks):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + yaml.safe_dump({
        "document": document.relative_path, "questions": blocks,
    }, allow_unicode=True) + "---\n", encoding="utf-8")


@pytest.mark.parametrize("embeddings_up", [False, True])
def test_worker_question_is_immediately_reviewable(client, session, settings, embedder, embeddings_up):
    document = setup_document(client, session, settings)
    embedder.up = embeddings_up
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
    response = client.post(f"/jobs/{job['id']}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD]},
    })
    assert response.status_code == 200, response.text
    question_id = response.json()["outcome"]["created"][0]
    state = session.get(QuestionState, question_id)
    assert state is not None, "Pregunta activa sin QuestionState"
    assert (state.state, state.due, state.reps, state.lapses, state.stability) == ("new", None, 0, 0, 0)
    review(client, question_id)
    session.expire_all()
    assert session.get(QuestionState, question_id).reps == 1


def test_manual_import_repeated_sync_and_edit_preserve_history(client, session, settings):
    document = setup_document(client, session, settings)
    question_id = str(uuid4())
    path = projection_path(document, settings)
    blocks = [{"id": question_id, "type": "mcq", **PAYLOAD}]
    write_projection(path, document, blocks)
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 200, response.text
    state = session.get(QuestionState, question_id)
    assert state is not None, "Importación manual sin QuestionState"
    question = session.get(Question, question_id)
    assert question.source_document_id == document.id
    review(client, question_id)
    session.expire_all()
    before = {key: value for key, value in vars(session.get(QuestionState, question_id)).items()
              if not key.startswith("_")}
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 0, "imported": 0, "suspended": 0}
    blocks[0]["statement"] = "¿Qué estructura necesita BFS?"
    write_projection(path, document, blocks)
    assert client.post("/courses/grafos/sync", headers=headers("admin")).json()["updated"] == 1
    session.expire_all()
    after = {key: value for key, value in vars(session.get(QuestionState, question_id)).items()
             if not key.startswith("_")}
    assert before == after
    assert len(session.scalars(select(ReviewLog)).all()) == 1
    project_document_questions(session, document, settings)
    session.commit()
    assert question_id in path.read_text()


def test_reorder_duplicate_hashes_preserves_ids_and_question_sources(client, session, settings):
    original = "# A\n\nRepeated.\n\n# B\n\nDifferent.\n\n# C\n\nRepeated.\n"
    document = setup_document(client, session, settings, original)
    chunks = list(document.chunks)
    questions = [question_for(session, document, chunk) for chunk in chunks]
    ids = [chunk.id for chunk in chunks]
    edited = "# C\n\nRepeated.\n\n# A\n\nRepeated.\n\n# B\n\nDifferent.\n"
    upload(client, edited)
    session.expire_all()
    current = session.scalars(select(DocumentChunk).where(
        DocumentChunk.document_id == document.id, DocumentChunk.ordinal >= 0,
    ).order_by(DocumentChunk.ordinal)).all()
    assert [chunk.id for chunk in current] == [ids[0], ids[2], ids[1]]
    assert [session.get(Question, q.id).chunk_id for q in questions] == ids
    assert all(session.get(Question, q.id).status == "active" for q in questions)
    upload(client, "# A\n\nRepeated.\n\n# B\n\nDifferent.\n")
    session.expire_all()
    assert session.get(Question, questions[0].id).status == "active"
    assert session.get(Question, questions[2].id).status == "suspended"
    assert session.get(Question, questions[2].id).chunk_id == ids[2]


def test_changed_chunk_keeps_history_invalidates_jobs_and_vectors(client, session, settings, embedder):
    embedder.up = True
    document = setup_document(client, session, settings)
    chunks = list(document.chunks)
    questions = [question_for(session, document, chunk) for chunk in chunks]
    review(client, questions[0].id)
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    old_job = session.scalars(select(Job).where(Job.chunk_id == chunks[0].id)).one()
    upload(client, MARKDOWN.replace("Alpha.", "New alpha."))
    session.expire_all()
    assert session.get(Question, questions[0].id).status == "suspended"
    assert session.get(Question, questions[0].id).chunk_id == chunks[0].id
    assert session.get(Question, questions[1].id).status == "active"
    assert session.get(QuestionState, questions[0].id).reps == 1
    assert len(session.scalars(select(ReviewLog)).all()) == 1
    vector_ids = set(session.execute(text("SELECT rowid FROM vec_chunks")).scalars())
    assert chunks[0].id not in vector_ids
    assert chunks[1].id in vector_ids
    response = client.post(f"/jobs/{old_job.id}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD]},
    })
    assert response.status_code in (409, 422), response.text
    assert len(session.scalars(select(Question)).all()) == 3


def test_missing_file_and_reappearance_are_reversible(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    review(client, question.id)
    chunk_id, document_id = question.chunk_id, document.id
    path = settings.courses_dir / "grafos" / document.relative_path
    path.unlink()
    assert client.post("/admin/rescan", headers=headers("admin")).json()["documents_gone"] == 1
    session.expire_all()
    assert session.get(Document, document_id) is not None, "rescan destruye el documento"
    assert session.get(Document, document_id).deleted_at is not None
    assert session.get(Question, question.id).chunk_id == chunk_id
    assert session.get(Question, question.id).status == "suspended"
    assert client.post("/admin/rescan", headers=headers("admin")).json()["documents_gone"] == 0
    path.write_text(MARKDOWN)
    client.post("/admin/rescan", headers=headers("admin"))
    session.expire_all()
    assert session.get(Document, document_id).deleted_at is None
    assert session.get(Question, question.id).status == "active"
    assert session.get(QuestionState, question.id).reps == 1
    assert len(session.scalars(select(ReviewLog)).all()) == 1


def test_projection_names_do_not_collide(client, session, settings):
    document = setup_document(client, session, settings, filename="one/topic.md")
    first_path = projection_path(document, settings)
    second_data = upload(client, filename="two/topic.md")
    second = session.get(Document, second_data["id"])
    assert first_path != projection_path(second, settings), "Proyecciones homónimas colisionan"


@pytest.mark.parametrize("invalid", ["no-frontmatter", "bad-yaml", "duplicate-key", "duplicate-id", "bad-uuid"])
def test_invalid_sync_is_atomic_for_entire_course(client, session, settings, invalid):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    first_path = project_document_questions(session, document, settings)
    session.commit()
    data = yaml.safe_load(first_path.read_text().split("---", 2)[1])
    data["questions"][0]["statement"] = "This edit must roll back"
    write_projection(first_path, document, data["questions"])
    second = session.get(Document, upload(client, filename="other.md")["id"])
    bad_path = projection_path(second, settings)
    write_projection(bad_path, second, [])
    if invalid == "no-frontmatter":
        bad_path.write_text("Preguntas sin frontmatter")
    elif invalid == "bad-yaml":
        bad_path.write_text("---\nquestions: [\n---\n")
    elif invalid == "duplicate-key":
        bad_path.write_text(f"---\ndocument: {second.relative_path}\nquestions: []\nquestions: []\n---\n")
    elif invalid == "duplicate-id":
        block = {"id": str(uuid4()), **PAYLOAD}
        write_projection(bad_path, second, [block, block])
    else:
        write_projection(bad_path, second, [{"id": "not-a-uuid", **PAYLOAD}])
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 422, response.text
    session.expire_all()
    assert session.get(Question, question.id).payload == PAYLOAD


def test_projection_rollback_does_not_publish_uncommitted_data(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    path = project_document_questions(session, document, settings)
    session.commit()
    original = path.read_bytes()
    question.payload = {**PAYLOAD, "statement": "Uncommitted edit"}
    project_document_questions(session, document, settings)
    session.rollback()
    assert path.read_bytes() == original, "El archivo contiene datos de una transacción revertida"


def test_state_diagnostic_and_repair_are_idempotent(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    review(client, question.id)
    expected = session.get(QuestionState, question.id)
    expected_values = {key: value for key, value in vars(expected).items() if not key.startswith("_")}
    session.delete(expected)
    session.commit()
    response = client.get("/admin/integrity/question-states", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["missing_count"] == 1
    response = client.post("/admin/integrity/question-states/repair", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["repaired"] == 1
    session.expire_all()
    actual = session.get(QuestionState, question.id)
    assert {key: value for key, value in vars(actual).items() if not key.startswith("_")} == expected_values
    assert client.post("/admin/integrity/question-states/repair", headers=headers("admin")).json()["repaired"] == 0
    assert len(session.scalars(select(ReviewLog)).all()) == 1


def test_failed_projection_is_atomic_and_repairable_after_restart(client, app, session, settings, monkeypatch):
    from app.main import create_app
    from fastapi.testclient import TestClient
    from app.services import projection

    document = setup_document(client, session, settings)
    question = question_for(session, document)
    path = project_document_questions(session, document, settings)
    session.commit()
    original = path.read_bytes()
    with monkeypatch.context() as patch:
        def fail_replace(*args):
            raise OSError("disco de prueba no disponible")
        patch.setattr(projection.os, "replace", fail_replace)
        question.payload = {**PAYLOAD, "statement": "Contenido confirmado"}
        project_document_questions(session, document, settings)
        session.commit()
    assert path.read_bytes() == original
    pending = client.get("/admin/integrity/projections", headers=headers("admin")).json()
    assert pending["pending_count"] == 1
    assert "disco de prueba" in pending["documents"][0]["error"]
    assert client.post("/courses/grafos/sync", headers=headers("admin")).status_code == 422
    restarted = create_app(settings)
    with TestClient(restarted) as restarted_client:
        response = restarted_client.post("/admin/integrity/projections/repair", headers=headers("admin"))
        assert response.json() == {"projected": 1, "failed": 0}
        assert restarted_client.get("/admin/integrity/projections", headers=headers("admin")).json()["pending_count"] == 0
    assert "Contenido confirmado" in path.read_text()
    assert list(path.parent.glob(f".{path.name}.*")) == []


def test_legacy_projection_can_adopt_orphan_manual_question(client, session, settings):
    document = setup_document(client, session, settings)
    question = Question(course_id=document.course_id, payload=dict(PAYLOAD), chunk_id=None)
    session.add(question)
    session.commit()
    legacy_path = projection_path(document, settings).parent.parent / "apuntes-questions.md"
    write_projection(legacy_path, document, [{"id": question.id, **PAYLOAD}])
    for _ in range(2):
        response = client.post("/courses/grafos/sync", headers=headers("admin"))
        assert response.status_code == 200, response.text
        assert response.json()["imported"] == 0
    session.expire_all()
    assert session.get(Question, question.id).source_document_id == document.id
    assert session.get(QuestionState, question.id) is not None
    assert len(session.scalars(select(Question)).all()) == 1


def test_legacy_homonymous_projection_is_rejected_without_changes(client, session, settings):
    first = setup_document(client, session, settings, filename="one/topic.md")
    second = session.get(Document, upload(client, filename="two/topic.md")["id"])
    legacy = projection_path(first, settings).parent.parent / "topic-questions.md"
    write_projection(legacy, second, [{"id": str(uuid4()), **PAYLOAD}])
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 422
    assert list(session.scalars(select(Question))) == []


def test_restore_does_not_reactivate_previously_suspended_questions(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    question.status = "suspended"
    session.commit()
    path = settings.courses_dir / "grafos" / document.relative_path
    path.unlink()
    client.post("/admin/rescan", headers=headers("admin"))
    path.write_text(MARKDOWN)
    client.post("/admin/rescan", headers=headers("admin"))
    session.expire_all()
    assert session.get(Question, question.id).status == "suspended"


def test_removed_content_can_return_without_losing_review_progress(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    chunk_id = question.chunk_id
    review(client, question.id)
    upload(client, "# B\n\nBeta.\n\n# C\n\nGamma.\n")
    upload(client, MARKDOWN)
    session.expire_all()
    assert session.get(Question, question.id).chunk_id == chunk_id
    assert session.get(Question, question.id).status == "active"
    assert session.get(QuestionState, question.id).reps == 1


def test_repair_preserves_existing_state_and_ignores_unreviewed_discard(client, session, settings):
    document = setup_document(client, session, settings)
    existing = question_for(session, document)
    review(client, existing.id)
    missing = Question(course_id=document.course_id, payload=dict(PAYLOAD))
    discarded = Question(course_id=document.course_id, payload=dict(PAYLOAD), status="suspended")
    session.add_all([missing, discarded])
    session.commit()
    response = client.post("/admin/integrity/question-states/repair", headers=headers("admin"))
    assert response.json()["repaired"] == 1
    session.expire_all()
    assert session.get(QuestionState, existing.id).reps == 1
    assert session.get(QuestionState, missing.id).state == "new"
    assert session.get(QuestionState, discarded.id) is None


@pytest.mark.parametrize("role", ["review", "sync", "worker"])
def test_integrity_endpoints_require_admin(client, role):
    assert client.get("/admin/integrity/question-states", headers=headers(role)).status_code == 403
    assert client.post("/admin/integrity/question-states/repair", headers=headers(role)).status_code == 403
    assert client.get("/admin/integrity/projections", headers=headers(role)).status_code == 403
    assert client.post("/admin/integrity/projections/repair", headers=headers(role)).status_code == 403


def test_invalid_partial_worker_batch_does_not_create_questions(client, session, settings):
    document = setup_document(client, session, settings)
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
    response = client.post(f"/jobs/{job['id']}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD, {"answer": "inválida"}]},
    })
    assert response.status_code == 422
    assert list(session.scalars(select(Question))) == []
    assert list(session.scalars(select(QuestionState))) == []
    assert not projection_path(document, settings).exists()


def test_sync_rejects_uuid_owned_by_another_document_atomically(client, session, settings):
    first = setup_document(client, session, settings)
    first_question = question_for(session, first)
    second = session.get(Document, upload(client, filename="other.md")["id"])
    second_question = question_for(session, second)
    write_projection(projection_path(first, settings), first, [
        {"id": first_question.id, **PAYLOAD, "statement": "Debe revertirse"},
        {"id": second_question.id, **PAYLOAD},
    ])
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 422
    session.expire_all()
    assert session.get(Question, first_question.id).payload == PAYLOAD


def test_normalized_hash_retains_chunk_but_updates_content_and_vector(client, session, settings, embedder):
    settings.hash_normalized = True
    embedder.up = True
    document = setup_document(client, session, settings)
    original = document.chunks[0]
    question = question_for(session, document, original)
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    old_job = session.scalars(select(Job).where(Job.chunk_id == original.id)).one()
    upload(client, MARKDOWN.replace("Alpha.", "ALPHA!"))
    session.expire_all()
    assert session.get(DocumentChunk, original.id).content == "ALPHA!"
    assert session.get(Question, question.id).status == "active"
    assert session.get(Question, question.id).chunk_id == original.id
    assert session.get(Job, old_job.id).invalidated_at is not None
    assert session.get(DocumentChunk, original.id).embedded_at is not None
    assert session.execute(text("SELECT COUNT(*) FROM vec_chunks WHERE rowid=:id"), {"id": original.id}).scalar() == 1


def test_retained_worker_job_remains_applicable_after_other_section_changes(client, session, settings):
    document = setup_document(client, session, settings)
    client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    retained_job = session.scalars(select(Job).where(Job.chunk_id == document.chunks[1].id)).one()
    upload(client, MARKDOWN.replace("Alpha.", "Changed alpha."))
    response = client.post(f"/jobs/{retained_job.id}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"questions": [PAYLOAD]},
    })
    assert response.status_code == 200, response.text
    question_id = response.json()["outcome"]["created"][0]
    review(client, question_id)


def test_generation_skips_historical_chunks_and_missing_documents(client, session, settings):
    document = setup_document(client, session, settings)
    upload(client, MARKDOWN.replace("Alpha.", "Changed alpha."))
    response = client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    assert response.json()["enqueued"] == 3
    retired_id = session.scalars(select(DocumentChunk.id).where(DocumentChunk.retired_at.is_not(None))).one()
    assert session.scalars(select(Job).where(Job.chunk_id == retired_id)).first() is None
    (settings.courses_dir / "grafos" / document.relative_path).unlink()
    client.post("/admin/rescan", headers=headers("admin"))
    response = client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    assert response.json()["enqueued"] == 0
    assert client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"] is None
