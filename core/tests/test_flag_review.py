from uuid import uuid4

from sqlalchemy import select

from flashback_core.models import Job, QuestionFlag
from tests.conftest import headers
from tests.helpers import fix_output, question_for, setup_document
from tests.test_flags_and_capability import flag


def test_batch_threshold_and_force(client, session, settings):
    doc = setup_document(client, session, settings)
    questions = [question_for(session, doc) for _ in range(5)]
    for question in questions[:4]:
        assert flag(client, question.id).status_code == 200
    session.expire_all()
    assert session.scalar(select(Job).where(Job.type == "verify_flagged")) is None
    assert flag(client, questions[4].id).status_code == 200
    session.expire_all()
    job = session.scalar(select(Job).where(Job.type == "verify_flagged"))
    assert len(job.payload["questions"]) == len(job.payload["flag_ids"]) == 5
    assert set(job.payload) == {"questions", "flag_ids"}
    assert all(f.batch_job_id == job.id for f in session.scalars(select(QuestionFlag)))
    sixth = question_for(session, doc)
    flag(client, sixth.id)
    forced = client.post("/admin/flags/review-now", headers=headers("admin"))
    assert forced.status_code == 200 and forced.json()["job_id"] != job.id

from copy import deepcopy
import pytest
from flashback_core.models import Question, Verification
from tests.test_verification_pipeline import QUESTION, decision, send
from tests.test_mobile_sync import Replica, download


def flagged_question(client, session, settings):
    doc = setup_document(client, session, settings)
    q = question_for(session, doc)
    q.payload = deepcopy(QUESTION)
    q.state.reps = 7
    session.commit()
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    flag(client, q.id)
    cursor, _ = download(client, replica, "changes", cursor)
    assert ("question", q.id) not in replica.data
    job_id = client.post("/admin/flags/review-now", headers=headers("admin")).json()["job_id"]
    return q.id, job_id, replica, cursor


def flag_decision(qid, right, category=None):
    return {"items": [{"id": qid, "user_right": right, "c": category}], "journal_entry": "Revisada."}


def test_rejected_flag_returns_same_question_and_second_retires(client, session, settings):
    qid, jid, replica, cursor = flagged_question(client, session, settings)
    send(client, jid, flag_decision(qid, False))
    session.expire_all()
    q = session.get(Question, qid)
    assert q.status == "active" and q.payload == QUESTION and q.state.reps == 7 and q.flag_rejections == 1
    cursor, _ = download(client, replica, "changes", cursor)
    assert replica.data[("question", qid)]["state"]["reps"] == 7
    duplicate = client.post(f"/jobs/{jid}/result", headers=headers("worker"),
                            json={"worker_id": "fake", "output": flag_decision(qid, False)}).json()
    assert duplicate["duplicate"] is True
    assert session.query(Verification).filter_by(target_kind="flag").count() == 1
    assert flag(client, qid).json()["question_status"] == "retired"


@pytest.mark.parametrize("changed", [False, True])
def test_corrected_flag_approved_preserves_or_resets_fsrs(client, session, settings, changed):
    qid, jid, replica, cursor = flagged_question(client, session, settings)
    fix = send(client, jid, flag_decision(qid, True, "wrong_answer"))["fix_jobs"][0]
    corrected = deepcopy(QUESTION)
    corrected["statement"] = "¿Qué elementos une una arista en un grafo?"
    if changed:
        corrected["answer"] = "Nodos"
    result = send(client, fix, fix_output(qid, corrected))
    session.expire_all()
    assert session.get(Question, qid).payload == QUESTION
    result = send(client, result["verify_job_id"], decision(qid, "ok"))
    session.expire_all()
    old = session.get(Question, qid)
    new = session.get(Question, result["activated"][0])
    if changed:
        assert old.status == "retired" and new.id != old.id and new.replaces_id == old.id
        assert new.payload_version == 1 and new.state.reps == 0
    else:
        assert new.id == old.id and old.status == "active" and old.payload_version == 2 and old.state.reps == 7
    cursor, _ = download(client, replica, "changes", cursor)
    assert ("question", new.id) in replica.data


def test_unfixable_and_invalid_verdict(client, session, settings):
    qid, jid, _, _ = flagged_question(client, session, settings)
    invalid = client.post(f"/jobs/{jid}/result", headers=headers("worker"), json={
        "worker_id": "fake", "output": flag_decision(qid, True)})
    assert invalid.status_code == 422
    fix = send(client, jid, flag_decision(qid, True, "ambiguous"))["fix_jobs"][0]
    send(client, fix, fix_output(qid))
    session.expire_all()
    assert session.get(Question, qid).status == "retired"


def test_quality_metrics_and_admin_endpoints(client, session, settings):
    from flashback_core.models import GenerationRun, ReviewLog, utcnow
    from flashback_core.services.quality import quality_metrics
    doc = setup_document(client, session, settings)
    run = GenerationRun(kind="generate_questions", profile="generate", model="model-a", prompt_id="p", prompt_version=2, outcome="ok")
    invalid = GenerationRun(kind="generate_questions", profile="generate", model="model-a", prompt_id="p", prompt_version=2, outcome="invalid")
    session.add_all([run, invalid])
    session.flush()
    q = question_for(session, doc)
    q.run_id = run.id
    fid = str(uuid4())
    session.add(QuestionFlag(id=fid, question_id=q.id, flagged_at=utcnow(), status="accepted"))
    session.add_all([
        Verification(target_kind="question", target_id=q.id, verdict="ok", reviewer="r"),
        Verification(target_kind="question", target_id=q.id, verdict="bad", category="ambiguous", reviewer="r"),
        Verification(target_kind="flag", target_id=fid, verdict="bad", category="wrong_answer", user_right=True, reviewer="r"),
    ])
    for correct in (True, False, False):
        session.add(ReviewLog(id=str(uuid4()), question_id=q.id, rating="good" if correct else "again",
                              correct=correct, elapsed_ms=1000, reviewed_at=utcnow()))
    session.commit()
    metric = quality_metrics(session)[0]
    assert (metric["ok_rate"], metric["invalid_rate"], metric["user_right_rate"]) == (0.5, 0.5, 1.0)
    assert metric["flags"] == 1 and metric["failure_categories"] == {"ambiguous": 1}
    assert client.get("/admin/quality", headers=headers("admin")).json()["metrics"][0]["ok_rate"] == 0.5
    assert client.get("/admin/flags", headers=headers("admin")).json()["accepted"] == 1
    assert client.get("/admin/stats/coverage", headers=headers("admin")).json()["courses"][0]["covered_chunks"] == 1
    stats = client.get("/admin/stats/reviews", headers=headers("admin")).json()
    assert stats["reviews"] == 3 and stats["retention"] == 1 / 3
    assert stats["difficult_questions"][0]["id"] == q.id


def test_late_flag_result_ignored(client, session, settings):
    qid, jid, _, _ = flagged_question(client, session, settings)
    session.expire_all()
    session.get(Question, qid).status = "retired"
    session.commit()
    result = send(client, jid, flag_decision(qid, True, "ambiguous"))
    assert result["ignored"] == [qid] and not result["fix_jobs"]
    session.expire_all()
    assert session.get(Question, qid).status == "retired"


def test_corrected_flag_rejected_again_retires(client, session, settings):
    qid, jid, _, _ = flagged_question(client, session, settings)
    fix = send(client, jid, flag_decision(qid, True, "ambiguous"))["fix_jobs"][0]
    corrected = deepcopy(QUESTION)
    corrected["statement"] = "¿Qué elementos une una arista en un grafo?"
    verify = send(client, fix, fix_output(qid, corrected))["verify_job_id"]
    send(client, verify, decision(qid, "bad", "ambiguous"))
    session.expire_all()
    assert session.get(Question, qid).status == "retired"


def test_restore_missing_vector(client, session, settings, embedder):
    from sqlalchemy import text
    embedder.up = True
    qid, jid, _, _ = flagged_question(client, session, settings)
    send(client, jid, flag_decision(qid, False))
    session.expire_all()
    assert session.execute(text("select count(*) from vec_questions where question_id=:id"), {"id": qid}).scalar() == 1


def test_corrected_statement_refreshes_existing_vector(client, session, settings, embedder):
    from sqlalchemy import text
    from flashback_core.services.dedup import insert_question_vector
    embedder.up = True
    qid, jid, _, _ = flagged_question(client, session, settings)
    insert_question_vector(session, qid, [1.0] + [0.0] * 767)
    session.commit()
    fix = send(client, jid, flag_decision(qid, True, "ambiguous"))["fix_jobs"][0]
    corrected = deepcopy(QUESTION)
    corrected["statement"] = "¿Qué elementos une una arista en un grafo?"
    verify = send(client, fix, fix_output(qid, corrected))["verify_job_id"]
    send(client, verify, decision(qid, "ok"))
    session.expire_all()
    assert session.execute(text("select count(*) from vec_questions where question_id=:id"), {"id": qid}).scalar() == 1
    assert session.get(Question, qid).embedded_at is not None


def test_same_question_cannot_join_two_open_batches(client, session, settings):
    qid, jid, _, _ = flagged_question(client, session, settings)
    flag(client, qid)
    assert client.post("/admin/flags/review-now", headers=headers("admin")).json()["job_id"] is None
    send(client, jid, flag_decision(qid, False))
    session.expire_all()
    assert {f.status for f in session.scalars(select(QuestionFlag).where(QuestionFlag.question_id == qid))} == {"rejected"}


def test_flag_fix_is_a_batch_of_one_with_the_flag_category(client, session, settings):
    qid, jid, replica, cursor = flagged_question(client, session, settings)
    fix = send(client, jid, flag_decision(qid, True, "ambiguous"))["fix_jobs"][0]
    session.expire_all()
    payload = session.get(Job, fix).payload
    assert payload["origin"] == "flag" and [(q["id"], q["category"]) for q in payload["questions"]] == [(qid, "ambiguous")]
    assert payload["verifier_note"] and payload["round"] == 0
