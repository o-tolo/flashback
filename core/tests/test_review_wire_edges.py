"""Últimos límites del contrato JSON/outbox, comprobados antes de corregir."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from flashback_core.models import ReviewLog
from tests.conftest import headers, make_course
from tests.test_outbox_regressions import item, send, state_values
from tests.test_reviews import _question


WHEN = datetime(2025, 6, 1, 12, tzinfo=timezone.utc)


@pytest.mark.parametrize("instant", [1748779200, 1748779200.0, "1748779200"])
def test_json_timestamp_requires_explicit_iso_timezone(client, session, instant):
    question = _question(session, make_course(client)["id"])
    review = {**item(question.id, WHEN), "reviewed_at": instant}
    response = client.post("/reviews", json={"reviews": [review]}, headers=headers("review"))
    assert response.status_code == 422
    assert state_values(session, question.id)["reps"] == 0
    assert session.scalars(select(ReviewLog)).all() == []


def test_rejected_uuid_cannot_change_payload_later_in_same_batch(client, session):
    question = _question(session, make_course(client)["id"])
    unknown = item(str(uuid4()), WHEN)
    changed = {**unknown, "question_id": question.id}
    outcomes = send(client, [unknown, unknown, changed])
    assert [o["status"] for o in outcomes] == ["unknown_question", "unknown_question", "conflict"]
    assert outcomes[-1]["acknowledged"] is False
    assert outcomes[-1]["reason"] == "uuid_payload_mismatch"
    assert state_values(session, question.id)["reps"] == 0
    assert session.scalars(select(ReviewLog)).all() == []
