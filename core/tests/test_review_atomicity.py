"""El bloqueo y el rollback de SQLite nunca confirman media outbox."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from flashback_core.models import QuestionState, ReviewLog
from tests.conftest import headers, make_course
from tests.test_outbox_regressions import item, send
from tests.test_reviews import _question


def test_busy_database_returns_retryable_batch_then_accepts(client, app, session):
    question = _question(session, make_course(client)["id"])
    review = item(question.id, datetime.now(timezone.utc))
    with app.state.engine.connect() as writer:
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        response = client.post("/reviews", json={"reviews": [review]}, headers=headers("review"))
        assert response.status_code == 503
        assert response.json()["detail"]["retryable"] is True
        writer.rollback()
    assert session.scalars(select(ReviewLog)).all() == []
    assert send(client, [review])[0]["status"] == "applied"


def test_commit_failure_rolls_back_logs_and_states(client, app, session):
    course = make_course(client)
    questions = [_question(session, course["id"]) for _ in range(2)]
    # Fallo de almacenamiento en el commit real de la sesión HTTP.
    from sqlalchemy.orm import Session
    def disk_failure(current):
        if any(isinstance(obj, QuestionState) for obj in current.dirty):
            raise OperationalError("COMMIT", {}, OSError("disk I/O error"))
    event.listen(Session, "before_commit", disk_failure)
    try:
        reviews = [item(q.id, datetime.now(timezone.utc)) for q in questions]
        response = client.post("/reviews", json={"reviews": reviews}, headers=headers("review"))
        assert response.status_code == 503
    finally:
        event.remove(Session, "before_commit", disk_failure)
    session.expire_all()
    assert session.scalars(select(ReviewLog)).all() == []
    assert [session.get(QuestionState, q.id).reps for q in questions] == [0, 0]
    assert [o["status"] for o in send(client, reviews)] == ["applied", "applied"]
