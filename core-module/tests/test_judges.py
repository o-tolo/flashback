"""Juicios y reversión C2: HTTP real, SQLite/vec0 y proyección tras commit."""

import pytest
import yaml
from sqlalchemy import select

from app.models import Document, Job, JudgeDecision, Question, QuestionState, ReviewLog
from app.services.projection import project_document_questions, projection_path
from tests.conftest import headers
from tests.test_integrity import (
    MARKDOWN, PAYLOAD, question_for, review, setup_document, upload,
)


def projected_ids(path):
    return [block["id"] for block in yaml.safe_load(path.read_text().split("---", 2)[1])["questions"]]


def judge(client, session, question, kind="qa", verdict=None):
    job = Job(type=f"judge_{kind}", course_id=question.course_id, chunk_id=question.chunk_id,
              payload={"question_id": question.id}, priority=5)
    session.add(job)
    session.commit()
    claimed = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker"))
    assert claimed.json()["job"]["id"] == job.id
    response = client.post(f"/jobs/{job.id}/result", headers=headers("worker"), json={
        "worker_id": "w", "result": {"verdict": verdict or ("invalid" if kind == "qa" else "duplicate"),
                                     "reasoning": "Motivo registrado"},
    })
    assert response.status_code == 200, response.text
    session.expire_all()
    return session.scalars(select(JudgeDecision).where(JudgeDecision.job_id == job.id)).one()


def revert(client, decision_id, role="admin"):
    return client.post(f"/admin/judge-decisions/{decision_id}/revert", headers=headers(role))


@pytest.mark.parametrize("kind", ["qa", "dedup"])
def test_judge_and_revert_keep_projection_and_progress_consistent(client, session, settings, kind):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    review(client, question.id)
    session.expire_all()
    before = {key: value for key, value in vars(session.get(QuestionState, question.id)).items()
              if not key.startswith("_")}
    path = project_document_questions(session, document, settings)
    session.commit()
    assert question.id in projected_ids(path)
    decision = judge(client, session, question, kind)
    assert session.get(Question, question.id).status == "suspended"
    assert question.id not in projected_ids(path), "La proyección aún muestra una pregunta suspendida"
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "active"
    assert question.id in projected_ids(path)
    session.expire_all()
    assert session.get(JudgeDecision, decision.id).reverted
    assert session.get(JudgeDecision, decision.id).reverted_at is not None
    assert session.get(QuestionState, question.id).reps == 1
    after = {key: value for key, value in vars(session.get(QuestionState, question.id)).items()
             if not key.startswith("_")}
    assert before == after
    assert len(session.scalars(select(ReviewLog)).all()) == 1
    contents = path.read_bytes()
    assert revert(client, decision.id).json()["already_reverted"] is True
    assert path.read_bytes() == contents


@pytest.mark.parametrize("role", ["review", "sync", "worker"])
def test_revert_is_admin_only(client, role):
    assert revert(client, 1, role).status_code == 403


def test_revert_missing_decision_returns_404(client):
    assert revert(client, 987654).status_code == 404
    assert client.post("/admin/judge-decisions/1/revert").status_code == 401


@pytest.mark.parametrize("missing", ["chunk", "document"])
def test_revert_never_reactivates_missing_source(client, session, settings, missing):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    decision = judge(client, session, question)
    if missing == "chunk":
        upload(client, MARKDOWN.replace("Alpha.", "Contenido distinto."))
    else:
        (settings.courses_dir / "grafos" / document.relative_path).unlink()
        client.post("/admin/rescan", headers=headers("admin"))
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "suspended"
    assert response.json()["blocked_reason"] == "source_not_current"
    assert question.id not in projected_ids(projection_path(document, settings))
    session.expire_all()
    assert session.get(Question, question.id).source_suspended
    upload(client, MARKDOWN)
    session.expire_all()
    assert session.get(Question, question.id).status == "active"
    assert session.get(JudgeDecision, decision.id).reverted


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_reverting_one_decision_cannot_bypass_another(client, session, settings, order):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    decisions = [judge(client, session, question, kind) for kind in ["qa", "dedup"]]
    first = revert(client, decisions[order[0]].id)
    assert first.status_code == 200, first.text
    assert first.json()["question_status"] == "suspended"
    assert first.json()["blocked_reason"] == "another_decision"
    second = revert(client, decisions[order[1]].id)
    assert second.status_code == 200, second.text
    assert second.json()["question_status"] == "active"
    session.expire_all()
    assert session.get(QuestionState, question.id).reps == 0


def test_revert_preserves_manual_suspension_that_predated_judge(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    question.status = "suspended"
    session.commit()
    decision = judge(client, session, question)
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "suspended"
    session.expire_all()
    assert session.get(JudgeDecision, decision.id).previous_status == "suspended"
    assert not session.get(Question, question.id).source_suspended


@pytest.mark.parametrize("kind, verdict", [("qa", "valid"), ("dedup", "distinct")])
def test_reverting_positive_judgment_does_not_change_question_status(client, session, settings, kind, verdict):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    decision = judge(client, session, question, kind, verdict)
    question.status = "suspended"
    session.commit()
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "suspended"


def test_revert_legacy_drop_creates_initial_state_only_when_now_reviewable(client, session, settings):
    document = setup_document(client, session, settings)
    question = Question(course_id=document.course_id, chunk_id=document.chunks[0].id,
                        source_document_id=document.id, payload=dict(PAYLOAD), status="suspended")
    session.add(question)
    session.flush()
    decision = JudgeDecision(kind="dedup", question_id=question.id, verdict="dropped", reasoning="Registro anterior")
    session.add(decision)
    session.commit()
    assert session.get(QuestionState, question.id) is None
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "active"
    session.expire_all()
    state = session.get(QuestionState, question.id)
    assert state is not None and state.state == "new" and state.reps == 0 and state.due is None


def test_revert_rejects_invalid_legacy_mcq_without_partial_changes(client, session, settings):
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    decision = judge(client, session, question)
    question.payload = {**PAYLOAD, "distractors": ["Solo uno"]}
    session.commit()
    response = revert(client, decision.id)
    assert response.status_code == 409, response.text
    session.expire_all()
    assert not session.get(JudgeDecision, decision.id).reverted
    assert session.get(Question, question.id).status == "suspended"


@pytest.mark.parametrize("operation", ["judge", "revert"])
def test_judge_projection_failure_is_persistently_repairable(client, session, settings, monkeypatch, operation):
    from app.services import projection
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    path = project_document_questions(session, document, settings)
    session.commit()
    decision = judge(client, session, question) if operation == "revert" else None
    original = path.read_bytes()
    with monkeypatch.context() as patch:
        def fail_replace(*args):
            raise OSError("fallo de escritura C2")
        patch.setattr(projection.os, "replace", fail_replace)
        if operation == "judge":
            decision = judge(client, session, question)
        else:
            response = revert(client, decision.id)
            assert response.status_code == 200, response.text
    assert path.read_bytes() == original
    assert client.get("/admin/integrity/projections", headers=headers("admin")).json()["pending_count"] == 1
    assert client.post("/admin/integrity/projections/repair", headers=headers("admin")).json() == {"projected": 1, "failed": 0}
    assert (question.id in projected_ids(path)) == (operation == "revert")


def test_judge_rollback_keeps_database_and_projection_unchanged(client, session, settings, embedder):
    from app.services.results import process_result
    document = setup_document(client, session, settings)
    question = question_for(session, document)
    path = project_document_questions(session, document, settings)
    session.commit()
    original = path.read_bytes()
    job = Job(type="judge_qa", course_id=document.course_id, chunk_id=question.chunk_id,
              payload={"question_id": question.id})
    session.add(job)
    session.commit()
    process_result(session, job, {"verdict": "invalid"}, settings, embedder)
    session.flush()
    session.rollback()
    assert path.read_bytes() == original
    assert session.get(Question, question.id).status == "active"
    assert session.scalars(select(JudgeDecision)).first() is None


@pytest.mark.parametrize("has_state", [False, True])
def test_revert_rollback_never_publishes_or_keeps_partial_state(client, session, settings, has_state):
    from app.services.judges import revert_judge_decision
    from app.scheduler.fsrs import FSRSScheduler
    document = setup_document(client, session, settings)
    if has_state:
        question = question_for(session, document)
        decision = judge(client, session, question)
    else:
        question = Question(course_id=document.course_id, chunk_id=document.chunks[0].id,
                            payload=dict(PAYLOAD), status="suspended")
        session.add(question)
        session.flush()
        decision = JudgeDecision(kind="dedup", question_id=question.id, verdict="dropped")
        session.add(decision)
        session.commit()
    path = project_document_questions(session, document, settings)
    session.commit()
    original = path.read_bytes()
    revert_judge_decision(session, decision, settings, FSRSScheduler())
    session.flush()
    session.rollback()
    assert session.get(Question, question.id).status == "suspended"
    assert not session.get(JudgeDecision, decision.id).reverted
    assert (session.get(QuestionState, question.id) is not None) == has_state
    assert path.read_bytes() == original


def test_manual_question_without_chunk_is_projected_on_judge_and_revert(client, session, settings):
    from uuid import uuid4
    from tests.test_integrity import write_projection
    document = setup_document(client, session, settings)
    question_id = str(uuid4())
    path = projection_path(document, settings)
    write_projection(path, document, [{"id": question_id, **PAYLOAD}])
    assert client.post("/courses/grafos/sync", headers=headers("admin")).status_code == 200
    question = session.get(Question, question_id)
    assert question.chunk_id is None
    decision = judge(client, session, question)
    assert question_id not in projected_ids(path)
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["question_status"] == "active"
    assert question_id in projected_ids(path)


def test_legacy_question_with_unknown_origin_is_not_reactivated(client, session, settings):
    document = setup_document(client, session, settings)
    question = Question(course_id=document.course_id, chunk_id=None, source_document_id=None,
                        payload=dict(PAYLOAD), status="suspended")
    session.add(question)
    session.flush()
    decision = JudgeDecision(kind="qa", question_id=question.id, verdict="invalid")
    session.add(decision)
    session.commit()
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    assert response.json()["blocked_reason"] == "source_not_current"
    assert response.json()["question_status"] == "suspended"
