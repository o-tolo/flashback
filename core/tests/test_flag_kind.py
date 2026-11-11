"""Marca «Mejorar explicación»: no oculta la pregunta ni pasa por el revisor de marcas erróneas."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from flashback_core.models import Job, Question, QuestionFlag
from tests.conftest import headers
from tests.helpers import question_for, setup_document
from tests.test_improve_explanation import GOOD, claim, send


def flag(client, question_id, **extra):
    return client.post("/flags", headers=headers("review"), json={
        "id": str(uuid4()), "question_id": question_id, "flagged_at": datetime.now(timezone.utc).isoformat(), **extra})


def kinds(session, type_):
    return list(session.scalars(select(Job).where(Job.type == type_).order_by(Job.id)))


def active_question(client, session, settings):
    return question_for(session, setup_document(client, session, settings))


def test_default_flag_is_still_a_wrong_question_flag(client, session, settings):
    question = active_question(client, session, settings)
    response = flag(client, question.id)
    assert response.status_code == 200 and response.json()["question_status"] == "flagged"
    session.expire_all()
    assert session.get(Question, question.id).status == "flagged"
    assert session.scalars(select(QuestionFlag)).one().kind == "wrong" and not kinds(session, "improve_explanation")


def test_explanation_flag_keeps_the_question_active_and_queues_an_improvement(client, session, settings):
    question = active_question(client, session, settings)
    response = flag(client, question.id, kind="explanation")
    assert response.status_code == 200 and response.json() == {"id": response.json()["id"], "status": "recorded",
                                                              "acknowledged": True, "question_status": "active"}
    session.expire_all()
    assert session.get(Question, question.id).status == "active"
    stored = session.scalars(select(QuestionFlag)).one()
    assert stored.kind == "explanation" and stored.status == "pending"
    job = kinds(session, "improve_explanation")[0]
    assert job.priority == settings.priority_manual and job.payload["question_id"] == question.id


def test_two_explanation_flags_queue_only_one_job(client, session, settings):
    question = active_question(client, session, settings)
    flag(client, question.id, kind="explanation")
    flag(client, question.id, kind="explanation")
    session.expire_all()
    assert len(kinds(session, "improve_explanation")) == 1 and len(session.scalars(select(QuestionFlag)).all()) == 2


def test_unknown_kind_is_rejected(client, session, settings):
    question = active_question(client, session, settings)
    assert flag(client, question.id, kind="otra").status_code == 422


def test_explanation_flags_never_reach_the_flag_reviewer(client, session, settings):
    settings.flag_batch_size = 1
    question = active_question(client, session, settings)
    flag(client, question.id, kind="explanation")
    assert not kinds(session, "verify_flagged")
    forced = client.post("/admin/flags/review-now", headers=headers("admin"))
    assert forced.status_code == 200 and forced.json()["job_id"] is None


def test_flag_is_accepted_when_the_new_explanation_is_applied(client, session, settings):
    question = active_question(client, session, settings)
    flag(client, question.id, kind="explanation")
    job = claim(client)
    assert send(client, job["job_id"], GOOD).status_code == 200
    session.expire_all()
    assert session.scalars(select(QuestionFlag)).one().status == "accepted"
