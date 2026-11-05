"""H4 (lado Core): marcas idempotentes y negociación de offline_rescheduling."""

from datetime import datetime, timezone
from uuid import uuid4

from flashback_core.models import Question, QuestionFlag
from flashback_core.scheduler.fsrs import FSRSScheduler
from tests.conftest import headers
from tests.helpers import question_for, setup_document


def flag(client, question_id, flag_id=None, when=None):
    return client.post("/flags", headers=headers("review"), json={
        "id": flag_id or str(uuid4()), "question_id": question_id,
        "flagged_at": (when or datetime.now(timezone.utc)).isoformat()})


def test_flag_hides_question_idempotently_and_second_flag_after_rejection_retires(client, session, settings):
    question = question_for(session, setup_document(client, session, settings))
    fid = str(uuid4())
    when = datetime.now(timezone.utc)
    first = flag(client, question.id, fid, when).json()
    assert (first["status"], first["question_status"]) == ("recorded", "flagged")
    assert flag(client, question.id, fid, when).json()["status"] == "duplicate"
    assert flag(client, str(uuid4()), fid, when).json()["status"] == "conflict"
    assert flag(client, str(uuid4())).json()["status"] == "unknown_question"
    session.expire_all()
    assert session.get(Question, question.id).status == "flagged"
    assert len(session.query(QuestionFlag).all()) == 1
    # el revisor rechazó la marca (H7): la pregunta vuelve y la siguiente marca la retira
    question = session.get(Question, question.id)
    question.status, question.flag_rejections = "active", 1
    session.commit()
    assert flag(client, question.id).json()["question_status"] == "retired"


def test_offline_rescheduling_only_when_scheduler_versions_match(client, session, settings):
    setup_document(client, session, settings)
    version = FSRSScheduler.version
    on = client.get("/sync/bootstrap", headers=headers("review"), params={"scheduler_version": version}).json()
    off = client.get("/sync/bootstrap", headers=headers("review"), params={"scheduler_version": "otra-v9"}).json()
    none = client.get("/sync/bootstrap", headers=headers("review")).json()
    assert on["parameters"]["offline_rescheduling"] is True
    assert off["parameters"]["offline_rescheduling"] is False
    assert none["parameters"]["offline_rescheduling"] is False
    # el cursor no depende de la capacidad anunciada
    assert client.get("/sync/changes", headers=headers("review"),
                      params={"cursor": on["changes_cursor"], "scheduler_version": "otra-v9"}).status_code == 200


def test_stats_overview_keeps_v1_stale_field(client, session, settings):
    """El contrato móvil v1 solo admite cambios aditivos: `stale` sigue presente (siempre 0)."""
    setup_document(client, session, settings)
    data = client.get("/stats/overview", headers=headers("review")).json()
    assert data["global"]["stale"] == 0
