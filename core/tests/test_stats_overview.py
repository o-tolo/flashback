"""F4: logs canónicos, meta diaria, cobertura y calendario local real."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from flashback_core.models import Course, Question, QuestionState, ReviewLog
from flashback_core.services import stats
from tests.conftest import headers, make_course
from tests.test_outbox_regressions import item, send
from tests.helpers import PAYLOAD, question_for, setup_document
from tests.test_reviews import _question


def freeze(monkeypatch, instant):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    monkeypatch.setattr(stats, "datetime", Clock)


def get(client, path):
    response = client.get(path, headers=headers("review"))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("path", ["/stats/streak", "/stats/overview"])
@pytest.mark.parametrize("role,status", [(None, 401), ("sync", 403), ("worker", 403), ("admin", 200), ("review", 200)])
def test_stats_roles(client, path, role, status):
    assert client.get(path, headers=headers(role) if role else {}).status_code == status


def test_overview_counts_invalid_material_separately_and_tracks_coverage(client, session, settings, monkeypatch):
    now = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
    freeze(monkeypatch, now)
    document = setup_document(client, session, settings)
    active = question_for(session, document)
    second = _question(session, document.course_id)
    invalid = Question(course_id=document.course_id, payload={"statement": "Inválida"})
    suspended = Question(course_id=document.course_id, payload=dict(PAYLOAD), status="suspended")
    session.add_all([invalid, suspended])
    session.commit()
    snapshot = get(client, "/stats/overview")
    metric = snapshot["global"]
    assert metric["active"] == 3
    assert metric["reviewable"] == metric["new"] == 2
    assert metric["suspended"] == 1
    assert metric["due"] == metric["reviews_today"] == 0
    assert metric["coverage"]["total_chunks"] == len([c for c in document.chunks if c.retired_at is None])
    assert metric["coverage"]["covered_chunks"] == 1
    assert snapshot["courses"][0]["active"] == snapshot["groups"][0]["active"] == 3
    assert snapshot["timezone"] == "Europe/Madrid"
    assert snapshot["local_date"] == "2026-03-29"
    assert snapshot["calculated_at"].endswith("Z")
    reviews = [item(active.id, now - timedelta(hours=2), correct=False),
               item(active.id, now - timedelta(hours=1), correct=False),
               item(second.id, now - timedelta(hours=3))]
    send(client, list(reversed(reviews)) + [reviews[0]])
    updated = get(client, "/stats/overview")
    assert updated["global"]["reviews_today"] == 3
    assert updated["global"]["questions_reviewed_today"] == 2
    assert updated["global"]["new"] == 0
    assert updated["global"]["due"] == 1
    assert updated["global"]["states"] == {"new": 0, "learning": 0, "review": 1, "relearning": 1}
    assert updated["daily_usage"]["new_answered_today"] == 2
    assert len(session.scalars(select(ReviewLog)).all()) == 3
    send(client, reviews)
    assert get(client, "/stats/overview") == updated
    assert "elapsed_ms" not in str(updated)


def test_overview_due_includes_disabled_backlog_and_history_follows_current_group(client, session, monkeypatch):
    now = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
    freeze(monkeypatch, now)
    question = _question(session, make_course(client)["id"])
    send(client, [item(question.id, now - timedelta(hours=1), correct=False)])
    group = client.post("/review-groups", json={"name": "Pausa", "enabled": False}, headers=headers("admin")).json()
    response = client.put("/courses/grafos/review-group", json={"group_id": group["id"]}, headers=headers("admin"))
    assert response.status_code == 200
    snapshot = get(client, "/stats/overview")
    paused = next(g for g in snapshot["groups"] if g["id"] == group["id"])
    assert paused["enabled"] is False
    assert paused["due"] == paused["reviews_today"] == snapshot["global"]["due"] == 1
    general = next(g for g in snapshot["groups"] if g["id"] == 1)
    assert general["reviews_today"] == general["active"] == 0


def test_default_goal_is_twenty_and_active_days_are_separate(client, session, settings, monkeypatch):
    now = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
    freeze(monkeypatch, now)
    assert settings.daily_review_goal == 20
    question = _question(session, make_course(client)["id"])
    yesterday = now - timedelta(days=1)
    reviews = [item(question.id, yesterday + timedelta(seconds=i)) for i in range(20)]
    reviews += [item(question.id, now - timedelta(hours=1) + timedelta(seconds=i)) for i in range(19)]
    send(client, list(reversed(reviews)))
    snapshot = get(client, "/stats/streak")
    assert snapshot["streak"] == 1
    assert snapshot["active_days_streak"] == 2
    assert snapshot["today_reviews"] == 19
    assert snapshot["goal_met_today"] is False
    final = item(question.id, now)
    send(client, [final, final])
    result = get(client, "/stats/streak")
    assert result["streak"] == result["active_days_streak"] == 2
    assert result["today_reviews"] == result["goal"] == 20
    assert result["goal_met_today"] is True


@pytest.mark.parametrize("day", ["2026-03-29", "2025-10-26"])
def test_streak_goal_and_today_incomplete_across_dst(client, session, settings, monkeypatch, day):
    tz = ZoneInfo("Europe/Madrid")
    now = datetime.fromisoformat(day + "T12:00:00").replace(tzinfo=tz).astimezone(timezone.utc)
    freeze(monkeypatch, now)
    settings.daily_review_goal = 2
    question = _question(session, make_course(client)["id"])
    local_noon = now.astimezone(tz)
    reviews = []
    for days, count in ((2, 2), (1, 2), (0, 1)):
        for index in range(count):
            reviews.append(item(question.id, (local_noon - timedelta(days=days) + timedelta(minutes=index)).astimezone(timezone.utc)))
    send(client, list(reversed(reviews)))
    result = get(client, "/stats/streak")
    assert result["streak"] == 2
    assert result["active_days_streak"] == 3
    assert result["local_date"] == day
    send(client, [item(question.id, now - timedelta(minutes=1))])
    assert get(client, "/stats/streak")["streak"] == 3


def test_midnight_local_and_late_upload_have_canonical_dates(client, session, settings, monkeypatch):
    settings.daily_review_goal = 2
    now = datetime(2026, 3, 29, 22, 5, tzinfo=timezone.utc)  # 00:05 del 30, tras DST.
    freeze(monkeypatch, now)
    question = _question(session, make_course(client)["id"])
    yesterday = [item(question.id, datetime(2026, 3, 29, 21, 58 + n, tzinfo=timezone.utc)) for n in range(2)]
    today = item(question.id, datetime(2026, 3, 29, 22, 1, tzinfo=timezone.utc))
    send(client, [today] + list(reversed(yesterday)))
    overview = get(client, "/stats/overview")
    assert overview["local_date"] == "2026-03-30"
    assert overview["global"]["reviews_today"] == 1
    assert overview["daily_usage"]["new_answered_today"] == 0
    assert get(client, "/stats/streak")["streak"] == 1
    assert get(client, "/stats/streak")["active_days_streak"] == 2
