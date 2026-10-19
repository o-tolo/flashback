"""Regresiones reproducidas antes de F0/F1; SQLite y HTTP reales."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select

from app.db import make_engine
from app.models import QuestionState, ReviewLog
from tests.conftest import headers, make_course
from tests.test_reviews import _question


def item(question_id, when, *, review_id=None, correct=True):
    return {"id": review_id or str(uuid4()), "question_id": question_id,
            "correct": correct, "elapsed_ms": 6000, "reviewed_at": when.isoformat()}


def send(client, items):
    response = client.post("/reviews", json={"reviews": items}, headers=headers("review"))
    assert response.status_code == 200, response.text
    return response.json()["outcomes"]


def state_values(session, question_id):
    session.expire_all()
    state = session.get(QuestionState, question_id)
    return {key: getattr(state, key) for key in (
        "stability", "difficulty", "state", "due", "reps", "lapses", "last_review")}


def test_initial_revision_is_historical_not_current_orm(settings, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(settings.data_dir))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "0001")
    engine = make_engine(settings)
    try:
        assert "source_document_id" not in {
            c["name"] for c in inspect(engine).get_columns("questions")}
        assert "chunker_version" not in {
            c["name"] for c in inspect(engine).get_columns("documents")}
    finally:
        engine.dispose()


def test_duplicate_inside_one_batch(client, session):
    question = _question(session, make_course(client)["id"])
    review = item(question.id, datetime.now(timezone.utc) - timedelta(minutes=1))
    assert [o["status"] for o in send(client, [review, review])] == ["applied", "duplicate"]
    assert state_values(session, question.id)["reps"] == 1
    assert len(session.scalars(select(ReviewLog)).all()) == 1


def test_offline_order_converges(client, session):
    course = make_course(client)
    a, b, c = [_question(session, course["id"]) for _ in range(3)]
    start = datetime.now(timezone.utc) - timedelta(days=8)
    reviews = [item(a.id, start + timedelta(days=n), correct=n != 2) for n in (0, 2, 5)]
    send(client, reviews)
    inverse = [{**r, "id": str(uuid4()), "question_id": b.id} for r in reviews]
    send(client, list(reversed(inverse)))
    fragmented = [{**r, "id": str(uuid4()), "question_id": c.id} for r in reviews]
    for n in (2, 0, 1):
        send(client, [fragmented[n]])
    assert state_values(session, a.id) == state_values(session, b.id)
    assert state_values(session, a.id) == state_values(session, c.id)


def test_same_uuid_different_content_is_conflict(client, session):
    question = _question(session, make_course(client)["id"])
    review = item(question.id, datetime.now(timezone.utc) - timedelta(minutes=1))
    send(client, [review])
    assert send(client, [{**review, "correct": False}])[0]["status"] == "conflict"
    assert state_values(session, question.id)["reps"] == 1
