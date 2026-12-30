"""F3 acceptance: online snapshots, domain ordering and portable selection vectors."""

from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
import heapq
import json
from pathlib import Path
import random
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from flashback_core.models import Course, Question, QuestionState, ReviewGroup, ReviewLog, SyncChange
from flashback_core.routers import planning as planning_router
from flashback_core.scheduler.fsrs import FSRSScheduler
from flashback_core.services import mobile_sync, planning
from flashback_core.services.mcq import normalize_option
from tests.conftest import headers


NOW = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)
PAYLOAD = {
    "statement": "¿Cuál es la respuesta?", "answer": "París",
    "distractors": ["Roma", "Lima", "Oslo", "Quito", "Tokio"],
    "explanation": "París es la respuesta correcta.",
}
VECTORS = json.loads((Path(__file__).parent / "fixtures/planning_v1.json").read_text())


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(planning, "datetime", Clock)
    monkeypatch.setattr(mobile_sync, "datetime", Clock)


def group(session, number=2, weight=1, enabled=True):
    row = ReviewGroup(id=number, name=f"Grupo {number}", weight=weight, enabled=enabled)
    session.add(row)
    session.commit()
    return row


def course(session, number=11, group_id=1):
    row = Course(id=number, slug=f"curso-{number}", name=f"Curso {number}", review_group_id=group_id)
    session.add(row)
    session.commit()
    return row


def question(session, owner, number=1, *, new=False, payload=None, status="active", kind="mcq", **state):
    row = Question(id=str(UUID(int=number)), course_id=owner.id, payload=payload or dict(PAYLOAD),
                   status=status, type=kind)
    values = {"state": "new" if new else "review", "reps": 0 if new else 1,
              "lapses": 0, "stability": 0 if new else 1, "difficulty": 0 if new else 5,
              "due": None if new else (NOW - timedelta(days=1)).replace(tzinfo=None),
              "last_review": None if new else (NOW - timedelta(days=2)).replace(tzinfo=None)}
    values.update(state)
    row.state = QuestionState(**values)
    session.add(row)
    session.commit()
    return row


def log(session, row, number, at, elapsed_ms=1):
    session.add(ReviewLog(id=str(UUID(int=10000 + number)), question_id=row.id,
                          rating="good", correct=True, elapsed_ms=elapsed_ms,
                          reviewed_at=at.replace(tzinfo=None), scheduler_version=FSRSScheduler.version))
    session.commit()


def due(client, **params):
    response = client.get("/questions/due", params=params, headers=headers("review"))
    assert response.status_code == 200, response.text
    return response.json()


def ids(plan):
    return [candidate.question.id for candidate in plan["candidates"]]


def sync(client, kind="bootstrap", cursor=None):
    records, pages = [], []
    for _ in range(100):
        params = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get(f"/sync/{kind}", params=params, headers=headers("review"))
        assert response.status_code == 200, response.text
        page = response.json()
        records.extend(page["records"])
        pages.append(page)
        if not page["has_more"]:
            return records, page["changes_cursor"], pages
        cursor = page["next_cursor"]
    pytest.fail("sync pagination did not terminate")


def submit(client, reviews):
    response = client.post("/reviews", json={"reviews": reviews}, headers=headers("review"))
    assert response.status_code == 200, response.text
    return [outcome["status"] for outcome in response.json()["outcomes"]]


def review(row, number, at=NOW, elapsed_ms=1):
    return {"id": str(UUID(int=20000 + number)), "question_id": row.id, "correct": True,
            "elapsed_ms": elapsed_ms, "reviewed_at": at.isoformat()}


@pytest.mark.parametrize("role", [None, "worker", "sync", "review", "admin"])
def test_group_and_plan_roles(client, session, role):
    group(session)
    owner = course(session, group_id=2)
    auth = headers(role) if role else {}
    read_status = 200 if role in ("review", "admin") else 403 if role else 401
    for path in ("/review-groups", "/review-groups/2", "/questions/due"):
        assert client.get(path, headers=auth).status_code == read_status
    write_status = 403 if role else 401
    operations = [
        ("POST", "/review-groups", {"name": "Nuevo"}, 201),
        ("PUT", "/review-groups/2", {"name": "Actualizado", "weight": 2}, 200),
        ("PUT", f"/courses/{owner.slug}/review-group", {"group_id": 1}, 200),
        ("DELETE", "/review-groups/2", None, 200),
    ]
    for method, path, body, success in operations:
        response = client.request(method, path, json=body, headers=auth)
        assert response.status_code == (success if role == "admin" else write_status), response.text


@pytest.mark.parametrize("body", [
    {"name": ""}, {"name": " \t "}, {"name": "x" * 121},
    {"name": "X", "weight": 0}, {"name": "X", "weight": -1},
    {"name": "X", "weight": True}, {"name": "X", "weight": "2"},
    {"name": "X", "enabled": 1}, {"name": "X", "enabled": "false"},
])
def test_group_validation_rejects_invalid_writes(client, session, body):
    group(session)
    before = session.scalar(select(SyncChange.seq).order_by(SyncChange.seq.desc()).limit(1))
    for method, path in (("POST", "/review-groups"), ("PUT", "/review-groups/2")):
        response = client.request(method, path, json=body, headers=headers("admin"))
        assert response.status_code == 422, response.text
    session.expire_all()
    assert session.get(ReviewGroup, 2).name == "Grupo 2"
    assert session.scalar(select(SyncChange.seq).order_by(SyncChange.seq.desc()).limit(1)) == before


def test_groups_crud_conflicts_assignment_and_deltas(client, session):
    owner = course(session)
    _, cursor, _ = sync(client)
    response = client.post("/review-groups", json={"name": "  Especial  ", "weight": 0.25,
                                                  "enabled": False}, headers=headers("admin"))
    assert response.status_code == 201, response.text
    created = response.json()
    assert {k: created[k] for k in ("name", "weight", "enabled")} == {
        "name": "Especial", "weight": 0.25, "enabled": False}
    assert datetime.fromisoformat(created["created_at"]).utcoffset() == timedelta(0)
    group_id = created["id"]
    assert client.get(f"/review-groups/{group_id}", headers=headers("review")).json() == created
    assert client.post("/review-groups", json={"name": "Especial"},
                       headers=headers("admin")).status_code == 409
    response = client.put(f"/review-groups/{group_id}", json={"name": "Renombrado", "weight": 3,
                                                           "enabled": True}, headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["id"] == group_id
    assert response.json()["created_at"] == created["created_at"]
    assert response.json()["weight"] == 3 and response.json()["enabled"] is True
    assert client.put(f"/review-groups/{group_id}", json={"name": "General"},
                      headers=headers("admin")).status_code == 409
    assert client.get(f"/review-groups/{group_id}", headers=headers("review")).json()["name"] == "Renombrado"
    response = client.put(f"/courses/{owner.slug}/review-group", json={"group_id": group_id},
                          headers=headers("admin"))
    assert response.status_code == 200, response.text
    records, cursor, _ = sync(client, "changes", cursor)
    assert any(r["entity"] == "review_group" and r["data"]["name"] == "Renombrado" for r in records)
    assert any(r["entity"] == "course" and r["data"]["review_group_id"] == group_id for r in records)
    response = client.delete(f"/review-groups/{group_id}", params={"reassign_to": 1}, headers=headers("admin"))
    assert response.status_code == 200 and response.json() == {"deleted": group_id, "reassigned": 1}
    records, _, _ = sync(client, "changes", cursor)
    assert any(r["entity"] == "review_group" and r["id"] == str(group_id) and r["deleted"] for r in records)
    assert any(r["entity"] == "course" and r["data"]["review_group_id"] == 1 for r in records)
    assert client.get(f"/review-groups/{group_id}", headers=headers("review")).status_code == 404


def test_general_cannot_be_deleted_and_unknown_resources_are_404(client, session):
    group(session)
    owner = course(session)
    for params in ({}, {"reassign_to": 2}):
        assert client.delete("/review-groups/1", params=params, headers=headers("admin")).status_code == 409
    assert client.get("/review-groups/1", headers=headers("review")).json()["name"] == "General"
    for method, path, body in [
        ("GET", "/review-groups/999", None), ("DELETE", "/review-groups/999", None),
        ("PUT", "/review-groups/999", {"name": "Ausente"}),
        ("PUT", f"/courses/{owner.slug}/review-group", {"group_id": 999}),
        ("PUT", "/courses/ausente/review-group", {"group_id": 1}),
    ]:
        assert client.request(method, path, json=body, headers=headers("admin")).status_code == 404
    session.expire_all()
    assert session.get(Course, owner.id).review_group_id == 1


@pytest.mark.parametrize("params,status", [({}, 409), ({"reassign_to": 2}, 422),
                                            ({"reassign_to": 999}, 404), ({"reassign_to": 0}, 422)])
def test_assigned_group_requires_valid_explicit_destination(client, session, params, status):
    group(session)
    owners = [course(session, number, 2) for number in (11, 12)]
    _, cursor, _ = sync(client)
    response = client.delete("/review-groups/2", params=params, headers=headers("admin"))
    assert response.status_code == status, response.text
    session.expire_all()
    assert [session.get(Course, c.id).review_group_id for c in owners] == [2, 2]
    assert session.get(ReviewGroup, 2) is not None
    records, _, _ = sync(client, "changes", cursor)
    assert records == []


def test_reassignment_and_tombstone_rollback_together_then_retry(client, app, session):
    group(session)
    owners = [course(session, number, 2) for number in (11, 12)]
    _, cursor, _ = sync(client)
    reached_delete = []

    def fail_after_reassign(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("DELETE FROM REVIEW_GROUPS"):
            assert connection.exec_driver_sql("SELECT review_group_id FROM courses ORDER BY id").scalars().all() == [1, 1]
            reached_delete.append(True)
            raise OperationalError(statement, parameters, OSError("injected storage failure"))

    event.listen(app.state.engine, "before_cursor_execute", fail_after_reassign)
    try:
        response = TestClient(app, raise_server_exceptions=False).delete(
            "/review-groups/2", params={"reassign_to": 1}, headers=headers("admin"))
        assert response.status_code == 500
    finally:
        event.remove(app.state.engine, "before_cursor_execute", fail_after_reassign)
    assert reached_delete == [True]
    session.expire_all()
    assert [session.get(Course, c.id).review_group_id for c in owners] == [2, 2]
    assert session.get(ReviewGroup, 2) is not None
    assert sync(client, "changes", cursor)[0] == []
    response = client.delete("/review-groups/2", params={"reassign_to": 1}, headers=headers("admin"))
    assert response.status_code == 200 and response.json()["reassigned"] == 2
    records, _, _ = sync(client, "changes", cursor)
    assert {(r["entity"], r["id"]) for r in records} == {
        ("course", "11"), ("course", "12"), ("review_group", "2")}
    assert all(r["deleted"] if r["entity"] == "review_group" else r["data"]["review_group_id"] == 1
               for r in records)


@pytest.mark.parametrize("case", VECTORS["weighted_group_cases"])
def test_portable_weighted_group_vectors(case):
    weights = {int(key): value for key, value in case["weights"].items()}
    actual = [planning.weighted_group_at(weights, index) for index in case["indices"]]
    assert actual == case["expected_group_ids"]
    assert [planning.weighted_group_at(dict(reversed(list(weights.items()))), i)
            for i in case["indices"]] == actual


def test_weighted_stream_matches_exact_rational_event_merge():
    weights = {31: 0.7, 4: 0.2, 19: 0.1}
    queue = [(1 / Fraction(str(weight)), key, 1) for key, weight in weights.items()]
    heapq.heapify(queue)
    expected = []
    for _ in range(1000):
        _, key, count = heapq.heappop(queue)
        expected.append(key)
        heapq.heappush(queue, ((count + 1) / Fraction(str(weights[key])), key, count + 1))
    assert [planning.weighted_group_at(weights, index) for index in range(1000)] == expected


@pytest.mark.parametrize("case", VECTORS["slot_cases"])
def test_absolute_slot_vectors_include_local_date_budget_reviews_and_position(case):
    slots = [date.fromisoformat(case["local_date"]).toordinal()
             + case["reviews_today"] + position for position in case["positions"]]
    assert slots == case["absolute_slots"]
    weights = {int(key): value for key, value in case["weights"].items()}
    assert [planning.weighted_group_at(weights, slot) for slot in slots] == case["expected_group_ids"]


@pytest.mark.parametrize("case", VECTORS["selection_cases"])
def test_portable_two_phase_selection_vectors(case):
    groups = {g["id"]: ReviewGroup(**g) for g in case["groups"]}
    courses = {c["id"]: Course(**c) for c in case["courses"]}
    def instant(value):
        return None if value is None else datetime.fromtimestamp(value, timezone.utc).replace(tzinfo=None)

    candidates = [planning.Candidate(
        Question(id=c["id"]), courses[c["course_id"]], QuestionState(due=instant(c["due_unix"])),
        c["is_new"], c["retrievability"], instant(c.get("last_review_unix"))) for c in case["candidates"]]
    chosen = planning.select_candidates(candidates, groups, case["budget"], case["new_budget"], case["absolute_slot"],
                                        case["selection_version"], instant(case.get("now_unix")))
    assert [c.question.id for c in chosen] == case["expected_question_ids"]
    assert dict(Counter(c.course.review_group_id for c in chosen)) == {
        int(key): value for key, value in case["expected_group_quotas"].items()}
    assert len({c.question.id for c in chosen}) == len(chosen)


def test_new_questions_mix_courses_without_depending_on_course_id(session, settings, app):
    # Regresión: con v1 las nuevas salían por course_id y una sesión corta nunca llegaba a los cursos altos.
    group(session, 2, 1)
    owners = [course(session, number, 2) for number in (1, 3, 4, 5)]
    for owner in owners:
        for number in range(owner.id * 100, owner.id * 100 + 40):
            question(session, owner, number, new=True)
    plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW, limit=20)
    courses = [candidate.course.id for candidate in plan["candidates"]]
    assert set(courses) == {1, 3, 4, 5}
    assert all(a != b for a, b in zip(courses, courses[1:]))
    settings.selection_version = "weighted-finish-v1"
    legacy = planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW, limit=20)
    assert {candidate.course.id for candidate in legacy["candidates"]} == {1, 3}


def test_weighted_allocation_redistributes_exhausted_groups(session, settings, app):
    settings.daily_question_budget = 8
    group(session, 2, 99)
    group(session, 7, 1)
    heavy, light = course(session, 11, 2), course(session, 21, 7)
    only_heavy = question(session, heavy, 1)
    rest = [question(session, light, n) for n in range(2, 11)]
    plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW)
    assert len(ids(plan)) == 8 and only_heavy.id in ids(plan)
    assert set(ids(plan)) <= {only_heavy.id, *(q.id for q in rest)}
    assert plan["group_quotas"] == {2: 1, 7: 7}


def test_weights_retain_daily_proportions_and_small_group_is_not_starved(session, settings, app):
    group(session, 2, 99)
    group(session, 7, 1)
    for owner in (course(session, 11, 2), course(session, 21, 7)):
        for number in range(owner.id * 10, owner.id * 10 + 10):
            question(session, owner, number)
    settings.daily_question_budget = 1
    selected = []
    for offset in range(200):
        current = NOW + timedelta(days=offset)
        plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=current)
        selected.append(plan["candidates"][0].course.review_group_id)
    assert Counter(selected[:100]) == Counter({2: 99, 7: 1})
    assert Counter(selected[100:]) == Counter({2: 99, 7: 1})
    settings.daily_question_budget = 10
    session.get(ReviewGroup, 2).weight = 3
    session.commit()
    totals = Counter()
    for offset in range(4):
        plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW + timedelta(days=offset))
        assert plan["group_quotas"] in ({2: 8, 7: 2}, {2: 7, 7: 3})
        totals.update(plan["group_quotas"])
    assert totals == Counter({2: 30, 7: 10})


def test_real_scheduler_retrievability_precedes_due_age(client, session, app):
    owner = course(session)
    overdue = question(session, owner, 1, stability=100, due=(NOW - timedelta(days=10)).replace(tzinfo=None),
                       last_review=(NOW - timedelta(days=20)).replace(tzinfo=None))
    urgent = question(session, owner, 2, stability=0.1, due=(NOW - timedelta(hours=1)).replace(tzinfo=None))
    result = due(client)["questions"]
    assert [q["id"] for q in result] == [urgent.id, overdue.id]
    assert [q["retrievability"] for q in result] == pytest.approx([
        app.state.scheduler.retrievability(0.1, 2), app.state.scheduler.retrievability(100, 20)])


def test_due_precedes_new_globally_and_courses_alternate(client, session):
    group(session, 2, 99)
    group(session, 7, 1)
    a, b, c = course(session, 11, 2), course(session, 12, 2), course(session, 21, 7)
    old = [question(session, a, 1, stability=0.1), question(session, a, 2, stability=0.2),
           question(session, b, 3, stability=100), question(session, c, 4)]
    fresh = question(session, a, 5, new=True)
    result = due(client)["questions"]
    assert [q["is_new"] for q in result] == [False] * 4 + [True]
    assert {q["id"] for q in result[:4]} == {q.id for q in old}
    assert [q["id"] for q in result if q["group_id"] == 2] == [old[0].id, old[2].id, old[1].id, fresh.id]


@pytest.mark.parametrize("changes", [
    {"status": "suspended"}, {"status": "stale"}, {"kind": "open"},
    {"due": (NOW + timedelta(microseconds=1)).replace(tzinfo=None)},
    {"new": True, "due": (NOW + timedelta(days=1)).replace(tzinfo=None)},
    {"due": None}, {"state": "corrupt"}, {"reps": -1}, {"lapses": -1},
    {"stability": -1}, {"stability": float("inf")}, {"difficulty": -1}, {"difficulty": 11},
    {"payload": {**PAYLOAD, "distractors": ["Roma", " ROMA ", "Lima"]}},
    {"payload": {**PAYLOAD, "distractors": ["ＰＡＲＩＳ", "París", "Roma"]}},
    {"payload": {**PAYLOAD, "distractors": ["Roma", "Lima"]}},
])
def test_ineligible_and_corrupt_material_is_excluded_online_and_from_replica(client, session, changes):
    owner = course(session)
    valid = question(session, owner, 1)
    invalid = question(session, owner, 2, **changes)
    assert [q["id"] for q in due(client)["questions"]] == [valid.id]
    records, _, _ = sync(client)
    exported = {r["id"] for r in records if r["entity"] == "question"}
    if any(key in changes for key in ("due", "new")) and not any(key in changes for key in ("state", "reps", "lapses")):
        assert invalid.id in exported
    else:
        assert invalid.id not in exported


def test_due_exactly_now_and_new_without_due_are_eligible(client, session):
    owner = course(session)
    old = question(session, owner, 1, due=NOW.replace(tzinfo=None))
    fresh = question(session, owner, 2, new=True)
    assert [q["id"] for q in due(client)["questions"]] == [old.id, fresh.id]


def test_manual_requires_explicit_filters_and_can_include_disabled_groups(client, session):
    group(session, enabled=False)
    disabled, enabled = course(session, 11, 2), course(session, 21)
    hidden, visible = question(session, disabled, 1), question(session, enabled, 2)
    assert [q["id"] for q in due(client)["questions"]] == [visible.id]
    assert client.get("/questions/due", params={"mode": "manual"}, headers=headers("review")).status_code == 422
    assert due(client, group_ids=2)["questions"] == []
    for params in ({"group_ids": 2}, {"course_slugs": disabled.slug}):
        assert [q["id"] for q in due(client, mode="manual", **params)["questions"]] == [hidden.id]
    assert due(client, mode="manual", group_ids=2, course_slugs=enabled.slug)["questions"] == []
    for params in ({"group_ids": 999}, {"course_slugs": "ausente"}):
        assert client.get("/questions/due", params=params, headers=headers("review")).status_code == 404
    for params in ({"mode": "invalid"}, {"limit": 0}, {"limit": 501}):
        assert client.get("/questions/due", params=params, headers=headers("review")).status_code == 422


class FakeScheduler:
    version = "planning-test-v1"

    def __init__(self):
        self.calls = []

    def retrievability(self, stability, elapsed_days):
        self.calls.append((stability, elapsed_days))
        return stability / 100

    def schedule(self, state, rating, now):
        return replace(state, state="review", stability=10, difficulty=5, reps=state.reps + 1,
                       last_review=now, due=now + timedelta(minutes=5))


def test_scheduler_injection_controls_r_and_schedule(client, app, session):
    fake = FakeScheduler()
    app.state.scheduler = fake
    owner = course(session)
    later = question(session, owner, 1, stability=90)
    first = question(session, owner, 2, stability=10,
                     due=(NOW - timedelta(hours=1)).replace(tzinfo=None))
    fresh = question(session, owner, 3, new=True)
    result = due(client)["questions"]
    assert [q["id"] for q in result] == [first.id, later.id, fresh.id]
    assert [q["retrievability"] for q in result] == [0.1, 0.9, None]
    assert sorted(fake.calls) == [(10, 2), (90, 2)]
    assert submit(client, [review(fresh, 1)]) == ["applied"]
    session.expire_all()
    assert session.get(ReviewLog, str(UUID(int=20001))).scheduler_version == fake.version
    assert session.get(QuestionState, fresh.id).due == (NOW + timedelta(minutes=5)).replace(tzinfo=None)


def test_download_does_not_consume_and_daily_budget_counts_reviews_not_minutes(client, session, settings):
    settings.daily_question_budget, settings.new_questions_per_day = 3, 2
    owner = course(session)
    first, second, third = [question(session, owner, n, new=True) for n in range(1, 4)]
    initial = due(client)
    for _ in range(3):
        current = due(client)
        assert [q["id"] for q in current["questions"]] == [q["id"] for q in initial["questions"]]
        assert (current["reviews_today"], current["new_answered_today"],
                current["daily_budget_remaining"], current["new_budget_remaining"]) == (0, 0, 3, 2)
    reviews = [review(first, 1, NOW - timedelta(minutes=2), elapsed_ms=1),
               review(first, 2, NOW - timedelta(minutes=1), elapsed_ms=86_400_000)]
    assert submit(client, reviews) == ["applied", "applied"]
    after = due(client)
    assert (after["reviews_today"], after["new_answered_today"],
            after["daily_budget_remaining"], after["new_budget_remaining"]) == (2, 1, 1, 1)
    assert len(after["questions"]) == 1
    assert submit(client, reviews) == ["duplicate", "duplicate"]
    assert due(client)["reviews_today"] == 2
    assert submit(client, [review(second, 3)]) == ["applied"]
    exhausted = due(client)
    assert (exhausted["reviews_today"], exhausted["new_answered_today"],
            exhausted["daily_budget_remaining"], exhausted["new_budget_remaining"]) == (3, 2, 0, 0)
    assert exhausted["questions"] == []
    assert session.get(QuestionState, third.id).reps == 0


def test_new_usage_is_global_historical_first_and_ignores_filtered_out_courses(client, session, settings):
    settings.daily_question_budget, settings.new_questions_per_day = 10, 1
    group(session, enabled=False)
    hidden, visible = course(session, 11, 2), course(session, 21)
    old, first_today = question(session, hidden, 1, new=True), question(session, hidden, 2, new=True)
    question(session, visible, 3, new=True)
    assert submit(client, [review(old, 1, NOW - timedelta(days=2)),
                           review(old, 2, NOW - timedelta(hours=1))]) == ["applied", "applied"]
    result = due(client, course_slugs=visible.slug)
    assert result["reviews_today"] == 1 and result["new_answered_today"] == 0
    assert len(result["questions"]) == 1
    assert submit(client, [review(first_today, 3, NOW - timedelta(minutes=1))]) == ["applied"]
    result = due(client, course_slugs=visible.slug)
    assert result["new_answered_today"] == 1 and result["new_budget_remaining"] == 0
    assert result["questions"] == []
    assert submit(client, [review(first_today, 4, NOW - timedelta(days=1))]) == ["applied"]
    assert due(client, course_slugs=visible.slug)["new_answered_today"] == 0


@pytest.mark.parametrize("now,start,end,hours", [
    ("2026-03-29T12:00:00+00:00", "2026-03-28T23:00:00", "2026-03-29T22:00:00", 23),
    ("2025-10-26T12:00:00+00:00", "2025-10-25T22:00:00", "2025-10-26T23:00:00", 25),
])
def test_dst_day_bounds_and_usage_are_half_open(session, settings, app, now, start, end, hours):
    current, start, end = datetime.fromisoformat(now), datetime.fromisoformat(start), datetime.fromisoformat(end)
    day, actual_start, actual_end = planning.local_day_bounds(current, "Europe/Madrid")
    assert (actual_start, actual_end) == (start, end)
    assert (actual_end - actual_start) == timedelta(hours=hours)
    owner = course(session)
    for number, at in enumerate((start - timedelta(microseconds=1), start,
                                 end - timedelta(microseconds=1), end), 1):
        log(session, question(session, owner, number), number, at)
    plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=current)
    assert plan["local_date"] == day
    assert (plan["reviews_today"], plan["new_answered_today"]) == (2, 2)


def test_midnight_resets_limits_in_user_timezone_and_absolute_slot(session, settings, app, monkeypatch):
    settings.user_timezone = "America/Los_Angeles"
    settings.daily_question_budget = settings.new_questions_per_day = 1
    owner = course(session)
    row = question(session, owner)
    log(session, row, 1, datetime(2026, 3, 29, 6, 59, 59))
    before = datetime(2026, 3, 29, 6, 59, 59, tzinfo=timezone.utc)
    after = before + timedelta(seconds=1)
    blocked = planning.build_daily_plan(session, settings, app.state.scheduler, now=before)
    assert blocked["local_date"] == date(2026, 3, 28) and blocked["candidates"] == []
    calls = []
    original = planning.weighted_group_at

    def record_slot(weights, index):
        calls.append(index)
        return original(weights, index)

    monkeypatch.setattr(planning, "weighted_group_at", record_slot)
    reset = planning.build_daily_plan(session, settings, app.state.scheduler, now=after)
    assert reset["local_date"] == date(2026, 3, 29)
    assert (reset["reviews_today"], reset["new_answered_today"], reset["daily_budget_remaining"], reset["new_budget_remaining"]) == (0, 0, 1, 1)
    assert ids(reset) == [row.id]
    assert calls == [date(2026, 3, 29).toordinal()]


def test_review_count_advances_absolute_slots_and_limit_only_caps_download(session, settings, app, monkeypatch):
    settings.daily_question_budget = 7
    owner = course(session)
    rows = [question(session, owner, n) for n in range(1, 7)]
    log(session, rows[0], 1, NOW - timedelta(hours=1))
    log(session, rows[0], 2, NOW - timedelta(minutes=1))
    calls = []
    original = planning.weighted_group_at

    def record_slot(weights, index):
        calls.append(index)
        return original(weights, index)

    monkeypatch.setattr(planning, "weighted_group_at", record_slot)
    plan = planning.build_daily_plan(session, settings, app.state.scheduler, now=NOW, limit=3)
    assert len(ids(plan)) == 3 and plan["daily_budget_remaining"] == 5
    assert calls == [date(2026, 3, 29).toordinal() + 2 + position for position in range(3)]


@pytest.mark.parametrize("shown", [1, 3, 5])
def test_mcq_exact_unique_options_correct_mapping_and_seeded_variation(client, session, settings, monkeypatch, shown):
    settings.distractors_shown = shown
    row = question(session, course(session), new=True)

    def snapshot(seed):
        monkeypatch.setattr(planning_router, "random", random.Random(seed))
        return due(client)["questions"][0]

    first = snapshot(713)
    assert snapshot(713) == first
    samples = [snapshot(seed) for seed in range(12)]
    for result in samples:
        assert result["id"] == row.id and len(result["options"]) == shown + 1
        texts = [option["text"] for option in result["options"]]
        assert len({normalize_option(text) for text in texts}) == shown + 1
        assert texts.count(PAYLOAD["answer"]) == 1
        options = {option["id"]: option["text"] for option in result["options"]}
        assert len(options) == shown + 1 and options[result["correct_option_id"]] == PAYLOAD["answer"]
        assert set(texts) - {PAYLOAD["answer"]} <= set(PAYLOAD["distractors"])
    assert len({tuple(o["text"] for o in result["options"]) for result in samples}) > 1
    if shown < settings.distractors_stored:
        assert len({frozenset(o["text"] for o in result["options"]) for result in samples}) > 1


@pytest.mark.parametrize("collision", [" ＰＡＲÍＳ ", "parís", "  PARÍS  "])
def test_normalized_answer_collisions_are_never_served(client, session, collision):
    owner = course(session)
    question(session, owner, payload={**PAYLOAD, "distractors": [collision, "Roma", "Lima"]})
    assert due(client)["questions"] == []


def test_bootstrap_and_delta_usage_match_due_after_answers_and_retries(client, session, settings):
    settings.daily_question_budget, settings.new_questions_per_day = 4, 2
    owner = course(session)
    fresh = question(session, owner, 1, new=True)
    old = question(session, owner, 2, new=True)
    outstanding = question(session, owner, 3)
    assert submit(client, [review(old, 1, NOW - timedelta(days=2))]) == ["applied"]
    replica = {}
    records, cursor, pages = sync(client)
    for record in records:
        replica[(record["entity"], record["id"])] = record["data"]
    usage_keys = {"local_date", "reviews_today", "new_answered_today", "daily_budget_remaining", "new_budget_remaining"}

    def assert_usage(pages, expected):
        online = due(client)
        assert {key: online[key] for key in usage_keys} == expected
        for page in pages:
            assert page["daily_usage"] == expected
        return online

    expected = dict(local_date="2026-03-29", reviews_today=0, new_answered_today=0,
                    daily_budget_remaining=4, new_budget_remaining=2)
    online = assert_usage(pages, expected)
    assert any(row["id"] == outstanding.id and row["due"] is not None for row in online["questions"])
    for row in online["questions"]:
        assert row["due"] == replica[("question", row["id"])]["state"]["due"]
    answers = [review(fresh, 2, NOW - timedelta(minutes=2)), review(old, 3, NOW - timedelta(minutes=1))]
    assert submit(client, answers) == ["applied", "applied"]
    assert submit(client, answers) == ["duplicate", "duplicate"]
    conflicting = {**answers[0], "elapsed_ms": 999}
    unknown = {**review(fresh, 4), "question_id": str(UUID(int=999))}
    assert submit(client, [conflicting, unknown]) == ["conflict", "unknown_question"]
    changes, _, pages = sync(client, "changes", cursor)
    expected.update(reviews_today=2, new_answered_today=1, daily_budget_remaining=2, new_budget_remaining=1)
    online = assert_usage(pages, expected)
    assert any(row["id"] == outstanding.id and row["due"] is not None for row in online["questions"])
    for record in changes:
        key = (record["entity"], record["id"])
        if record["deleted"]:
            replica.pop(key, None)
        else:
            replica[key] = record["data"]
    for row in online["questions"]:
        assert row["due"] == replica[("question", row["id"])]["state"]["due"]
    assert replica[("question", fresh.id)]["state"]["reps"] == 1
    _, _, bootstrap_pages = sync(client)
    assert_usage(bootstrap_pages, expected)


def test_online_plan_uses_one_read_snapshot_during_concurrent_commit(client, app, session):
    group(session)
    row = question(session, course(session, group_id=2))
    changed = []

    def write_between_plan_reads(connection, cursor, statement, parameters, context, executemany):
        if not changed and statement.lstrip().upper().startswith("SELECT") and "FROM courses" in statement:
            changed.append(True)
            with app.state.engine.begin() as writer:
                writer.execute(ReviewGroup.__table__.update().where(ReviewGroup.id == 2).values(enabled=False))
                writer.execute(QuestionState.__table__.update().where(QuestionState.question_id == row.id).values(
                    due=(NOW + timedelta(days=1)).replace(tzinfo=None)))
                writer.execute(ReviewLog.__table__.insert().values(id=str(UUID(int=30001)), question_id=row.id,
                    rating="good", correct=True, elapsed_ms=1, reviewed_at=NOW.replace(tzinfo=None)))

    event.listen(app.state.engine, "after_cursor_execute", write_between_plan_reads)
    try:
        initial = due(client)
    finally:
        event.remove(app.state.engine, "after_cursor_execute", write_between_plan_reads)
    assert changed == [True]
    assert [q["id"] for q in initial["questions"]] == [row.id]
    assert initial["reviews_today"] == 0 and initial["new_answered_today"] == 0
    assert datetime.fromisoformat(initial["questions"][0]["due"]) == NOW - timedelta(days=1)
    after = due(client)
    assert after["questions"] == [] and after["reviews_today"] == 1


def test_there_is_no_daily_limit_unless_configured(client, session):
    """Con la configuración por defecto el único tope de una sesión es el tamaño que pide el usuario."""
    group(session, 2, 1)
    owner = course(session, 11, 2)
    rows = [question(session, owner, number, new=True) for number in range(1, 91)]
    for number, row in enumerate(rows[:60], start=1):  # ya hay 60 respuestas hoy, más que el antiguo cupo de 50
        log(session, row, number, NOW - timedelta(hours=1))
    result = due(client, limit=80)
    assert len(result["questions"]) == 80  # ni los 20 estrenos ni las 50 respuestas de antes recortan la sesión
    assert result["new_budget_remaining"] > 20 and result["daily_budget_remaining"] > 50
