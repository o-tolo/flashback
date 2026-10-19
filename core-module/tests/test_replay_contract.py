"""F1: contrato HTTP, SQLite concurrente y caracterización numérica FSRS v1."""

import json
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier, Lock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.main import create_app
from app.models import Question, QuestionState, ReviewLog, ReviewReplayBase
from app.routers import reviews as reviews_router
from app.scheduler.base import CardState
from app.scheduler.fsrs import DEFAULT_WEIGHTS, FSRSScheduler
from app.services.replay import replay_logs
from tests.conftest import headers, make_course
from tests.test_final_regressions import item, send, state_values
from tests.test_reviews import _question

UTC = timezone.utc
WHEN = datetime(2025, 6, 1, 12, tzinfo=UTC)
FSRS = json.loads((Path(__file__).parent / "fixtures" / "fsrs_v1.json").read_text())
LOG_FIELDS = (
    "id", "question_id", "rating", "correct", "elapsed_ms", "reviewed_at",
    "received_at", "scheduler_version",
)


def _outcome(review, status, reason=None):
    return {
        "review_id": str(UUID(review["id"])), "status": status,
        "acknowledged": status != "conflict", "retryable": False, "reason": reason,
    }


def _logs(session, question_id):
    session.expire_all()
    rows = session.scalars(select(ReviewLog).where(
        ReviewLog.question_id == question_id).order_by(ReviewLog.reviewed_at, ReviewLog.id))
    return [{name: getattr(row, name) for name in LOG_FIELDS} for row in rows]


def _expected(*steps, base=None):
    state = base or CardState()
    for when, rating in steps:
        when = when.astimezone(UTC).replace(tzinfo=None)
        state = FSRSScheduler().schedule(state, rating, when)
    return asdict(state)


def test_concurrent_posts_same_uuid_use_distinct_sqlite_connections(app, client, session):
    question = _question(session, make_course(client)["id"])
    review = item(question.id, WHEN, correct=False)
    workers = 8
    gate = Barrier(workers)
    connections = set()
    guard = Lock()

    def rendezvous(conn, cursor, statement, parameters, context, executemany):
        if statement == "BEGIN IMMEDIATE":
            with guard:
                connections.add(id(conn.connection.driver_connection))
            gate.wait(timeout=15)

    def post():
        with TestClient(app) as concurrent_client:
            return send(concurrent_client, [review])[0]

    with app.state.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
        assert Path(conn.engine.url.database).is_file()
    event.listen(app.state.engine, "before_cursor_execute", rendezvous)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(post) for _ in range(workers)]
            outcomes = [future.result(timeout=30) for future in futures]
    finally:
        event.remove(app.state.engine, "before_cursor_execute", rendezvous)

    assert len(connections) == workers
    assert Counter(o["status"] for o in outcomes) == {"applied": 1, "duplicate": 7}
    assert all(o == _outcome(review, o["status"]) for o in outcomes)
    assert state_values(session, question.id) == _expected((WHEN, 1))
    logs = _logs(session, question.id)
    assert len(logs) == 1
    assert logs[0]["id"] == review["id"]
    assert logs[0]["rating"] == "again"
    assert send(client, [review]) == [_outcome(review, "duplicate")]
    assert _logs(session, question.id) == logs


def test_resend_survives_create_app_again_on_same_data_dir(app, client, session, settings):
    question = _question(session, make_course(client)["id"])
    question_id = question.id
    reviews = [item(question_id, WHEN + timedelta(days=n), correct=n != 0)
               for n in (0, 1, 4)]
    send(client, reviews)
    before = state_values(session, question_id)
    logs = _logs(session, question_id)
    session.close()
    client.close()
    app.state.engine.dispose()

    restarted = create_app(settings.model_copy(deep=True))
    try:
        assert restarted.state.engine is not app.state.engine
        assert restarted.state.engine.url.database == str(settings.db_path)
        with TestClient(restarted) as new_client:
            assert send(new_client, list(reversed(reviews))) == [
                _outcome(r, "duplicate") for r in reversed(reviews)]
        with restarted.state.session_factory() as new_session:
            assert state_values(new_session, question_id) == before
            assert _logs(new_session, question_id) == logs
            assert new_session.get(ReviewReplayBase, question_id) is None
    finally:
        restarted.state.engine.dispose()


@pytest.mark.parametrize("same_batch", [True, False], ids=["same-batch", "later-batch"])
@pytest.mark.parametrize("field", ["question_id", "correct", "elapsed_ms", "reviewed_at"])
def test_uuid_conflict_preserves_first_payload_and_applies_other_items(
    client, session, same_batch, field,
):
    course = make_course(client)
    question, other, independent = [_question(session, course["id"]) for _ in range(3)]
    original = item(question.id, WHEN)
    contradictory = {**original, field: {
        "question_id": other.id, "correct": False, "elapsed_ms": 6001,
        "reviewed_at": (WHEN + timedelta(microseconds=1)).isoformat(),
    }[field]}
    unrelated = item(independent.id, WHEN, correct=False)
    unknown = item(str(uuid4()), WHEN)
    if same_batch:
        prefix, expected_prefix = [original], [_outcome(original, "applied")]
        logs = None
    else:
        send(client, [original])
        logs = _logs(session, question.id)
        prefix, expected_prefix = [], []
    outcomes = send(client, prefix + [contradictory, original, unknown, unrelated])
    assert outcomes == expected_prefix + [
        _outcome(original, "conflict", "uuid_payload_mismatch"),
        _outcome(original, "duplicate"), _outcome(unknown, "unknown_question"),
        _outcome(unrelated, "applied"),
    ]
    assert state_values(session, question.id) == _expected((WHEN, 3))
    assert state_values(session, other.id) == asdict(CardState())
    assert state_values(session, independent.id) == _expected((WHEN, 1))
    persisted = _logs(session, question.id)
    assert len(persisted) == 1
    assert {k: persisted[0][k] for k in ("correct", "elapsed_ms", "reviewed_at")} == {
        "correct": True, "elapsed_ms": 6000, "reviewed_at": WHEN.replace(tzinfo=None),
    }
    if logs is not None:
        assert persisted == logs
    assert session.get(ReviewLog, unknown["id"]) is None
    assert len(session.scalars(select(ReviewLog)).all()) == 2


@pytest.mark.parametrize("delivery", ["chronological", "inverse-batch", "inverse-fragments"])
@pytest.mark.parametrize("instants", [
    ("2025-03-29T23:55:00+01:00", "2025-03-30T01:55:00+01:00",
     "2025-03-30T03:05:00+02:00"),
    ("2025-10-26T02:30:00+02:00", "2025-10-26T02:15:00+01:00",
     "2025-10-26T02:30:00+01:00"),
], ids=["midnight-spring-dst", "autumn-dst-fold"])
def test_utc_dst_and_id_ties_converge_with_inverse_delivery(client, session, delivery, instants):
    question = _question(session, make_course(client)["id"])
    times = [datetime.fromisoformat(t) for t in instants]
    madrid = ZoneInfo("Europe/Madrid")
    assert all(t.astimezone(madrid).utcoffset() == t.utcoffset() for t in times)
    times.append(times[-1].astimezone(UTC))
    ratings = [3, 2, 1, 4]
    reviews = [
        {**item(question.id, when, review_id=str(UUID(int=n + 1)), correct=rating != 1),
         "elapsed_ms": {1: 6000, 2: 13000, 3: 6000, 4: 2000}[rating]}
        for n, (when, rating) in enumerate(zip(times, ratings))
    ]
    canonical = _expected(*zip(times, ratings))
    assert canonical != _expected(*zip(times, [3, 2, 4, 1]))
    delivery_items = reviews if delivery == "chronological" else list(reversed(reviews))
    batches = [[r] for r in delivery_items] if delivery == "inverse-fragments" else [delivery_items]
    for batch in batches:
        assert send(client, batch) == [_outcome(r, "applied") for r in batch]
    assert state_values(session, question.id) == canonical
    logs = _logs(session, question.id)
    assert [r["id"] for r in logs] == [r["id"] for r in reviews]
    assert [r["reviewed_at"] for r in logs] == [t.astimezone(UTC).replace(tzinfo=None) for t in times]
    assert [r["rating"] for r in logs] == ["good", "hard", "again", "easy"]
    assert all(r["scheduler_version"] == FSRS["version"] for r in logs)
    assert session.get(ReviewReplayBase, question.id) is None


def test_duplicate_normalizes_uuid_case_and_equivalent_timezone(client, session):
    question = _question(session, make_course(client)["id"])
    original = item(question.id, WHEN, review_id="abcdefab-cdef-abcd-efab-cdefabcdefab")
    same = {**original, "id": original["id"].upper(), "question_id": question.id.upper(),
            "reviewed_at": WHEN.astimezone(ZoneInfo("Europe/Madrid")).isoformat()}
    assert send(client, [original, same]) == [
        _outcome(original, "applied"), _outcome(original, "duplicate")]
    assert state_values(session, question.id) == _expected((WHEN, 3))
    assert len(_logs(session, question.id)) == 1


def test_replay_uses_persisted_ratings_after_settings_thresholds_change(
    client, session, settings, monkeypatch,
):
    course = make_course(client)
    question, control = [_question(session, course["id"]) for _ in range(2)]
    tail = [
        {**item(question.id, WHEN + timedelta(days=n)), "elapsed_ms": elapsed}
        for n, elapsed in ((2, 6000), (4, 2000), (6, 13000))
    ]
    send(client, tail)
    logs = _logs(session, question.id)
    assert [r["rating"] for r in logs] == ["good", "easy", "hard"]
    earlier = item(question.id, WHEN, correct=False)
    control_reviews = [{**r, "id": str(uuid4()), "question_id": control.id} for r in [earlier] + tail]
    send(client, control_reviews)
    monkeypatch.setattr(settings, "fsrs_fast_ms", 10000)
    monkeypatch.setattr(settings, "fsrs_slow_ms", 20000)
    assert send(client, [earlier]) == [_outcome(earlier, "applied")]
    assert state_values(session, question.id) == state_values(session, control.id)
    assert state_values(session, question.id) == _expected(
        (WHEN, 1), (WHEN + timedelta(days=2), 3),
        (WHEN + timedelta(days=4), 4), (WHEN + timedelta(days=6), 2))
    assert _logs(session, question.id)[1:] == logs
    assert send(client, list(reversed(tail))) == [_outcome(r, "duplicate") for r in reversed(tail)]
    assert _logs(session, question.id)[1:] == logs


@pytest.mark.parametrize("source_suspended", [False, True], ids=["manual", "source"])
def test_late_reviews_update_suspended_question_without_reactivating(
    client, session, source_suspended,
):
    course = make_course(client)
    question, untouched = [_question(session, course["id"]) for _ in range(2)]
    recent = item(question.id, WHEN + timedelta(days=2))
    send(client, [recent])
    logs = _logs(session, question.id)
    question.status = "suspended"
    question.source_suspended = source_suspended
    session.commit()
    untouched_before = state_values(session, untouched.id)
    earlier = item(question.id, WHEN, correct=False)
    assert send(client, [earlier, recent]) == [
        _outcome(earlier, "applied"), _outcome(recent, "duplicate")]
    assert state_values(session, question.id) == _expected((WHEN, 1), (WHEN + timedelta(days=2), 3))
    assert state_values(session, untouched.id) == untouched_before
    persisted = session.get(Question, question.id)
    assert persisted.status == "suspended"
    assert persisted.source_suspended is source_suspended
    assert _logs(session, question.id)[1:] == logs


@pytest.mark.parametrize(("field", "bad"), [
    pytest.param("id", "not-a-uuid", id="invalid-review-uuid"),
    pytest.param("id", 17, id="integer-review-uuid"),
    pytest.param("id", None, id="null-review-uuid"),
    pytest.param("question_id", "bad", id="invalid-question-uuid"),
    pytest.param("question_id", True, id="bool-question-uuid"),
    pytest.param("correct", 1, id="integer-correct"),
    pytest.param("correct", "true", id="string-correct"),
    pytest.param("correct", None, id="null-correct"),
    pytest.param("correct", [], id="list-correct"),
    pytest.param("elapsed_ms", -1, id="negative-duration"),
    pytest.param("elapsed_ms", 86400001, id="duration-over-one-day"),
    pytest.param("elapsed_ms", 6000.0, id="float-duration"),
    pytest.param("elapsed_ms", True, id="bool-duration"),
    pytest.param("elapsed_ms", "6000", id="string-duration"),
    pytest.param("elapsed_ms", None, id="null-duration"),
    pytest.param("reviewed_at", "2025-06-01T12:00:00", id="naive-datetime"),
    pytest.param("reviewed_at", "2025-06-01", id="date-only"),
    pytest.param("reviewed_at", "invalid", id="invalid-datetime"),
    pytest.param("reviewed_at", "2025-02-30T12:00:00Z", id="impossible-date"),
    pytest.param("reviewed_at", "1999-12-31T23:59:59Z", id="before-year-2000"),
    pytest.param("reviewed_at", "2999-01-01T00:00:00Z", id="future-datetime"),
    pytest.param("reviewed_at", None, id="null-datetime"),
    pytest.param("reviewed_at", {}, id="object-datetime"),
])
def test_invalid_item_rejects_entire_batch_before_writing(client, session, field, bad):
    question = _question(session, make_course(client)["id"])
    before = state_values(session, question.id)
    valid = item(question.id, WHEN)
    invalid = {**item(question.id, WHEN), field: bad}
    response = client.post("/reviews", json={"reviews": [valid, invalid]}, headers=headers("review"))
    assert response.status_code == 422, response.text
    assert any(e["loc"] == ["body", "reviews", 1, field] for e in response.json()["detail"])
    assert state_values(session, question.id) == before
    assert _logs(session, question.id) == []
    assert session.scalars(select(ReviewReplayBase)).all() == []


@pytest.mark.parametrize("field", ["id", "question_id", "correct", "elapsed_ms", "reviewed_at"])
def test_required_review_fields(client, session, field):
    question = _question(session, make_course(client)["id"])
    review = item(question.id, WHEN)
    review.pop(field)
    response = client.post("/reviews", json={"reviews": [review]}, headers=headers("review"))
    assert response.status_code == 422, response.text
    assert any(e["loc"] == ["body", "reviews", 0, field] and e["type"] == "missing"
               for e in response.json()["detail"])
    assert _logs(session, question.id) == []


@pytest.mark.parametrize("body", [{}, {"reviews": []}, {"reviews": None}, {"reviews": {}},
                                   {"reviews": "invalid"}], ids=["missing", "empty", "null", "object", "string"])
def test_invalid_batch_shape(client, session, body):
    response = client.post("/reviews", json=body, headers=headers("review"))
    assert response.status_code == 422, response.text
    assert session.scalars(select(ReviewLog)).all() == []


@pytest.mark.parametrize("size", [500, 501])
def test_batch_size_boundary(client, session, size):
    question = _question(session, make_course(client)["id"])
    reviews = [item(question.id, WHEN, review_id=str(UUID(int=n + 1))) for n in range(size)]
    response = client.post("/reviews", json={"reviews": reviews}, headers=headers("review"))
    if size == 501:
        assert response.status_code == 422, response.text
        assert _logs(session, question.id) == []
        assert state_values(session, question.id) == asdict(CardState())
    else:
        assert response.status_code == 200, response.text
        assert response.json()["outcomes"] == [_outcome(r, "applied") for r in reviews]
        assert len(_logs(session, question.id)) == 500
        assert state_values(session, question.id) == _expected(*[(WHEN, 3)] * 500)


@pytest.mark.parametrize(("elapsed", "rating"), [(0, "easy"), (86400000, "hard")])
def test_duration_endpoints_are_persisted(client, session, elapsed, rating):
    question = _question(session, make_course(client)["id"])
    review = {**item(question.id, WHEN), "elapsed_ms": elapsed}
    assert send(client, [review]) == [_outcome(review, "applied")]
    log = _logs(session, question.id)[0]
    assert log["elapsed_ms"] == elapsed
    assert log["rating"] == rating


@pytest.mark.parametrize(("instant", "accepted"), [
    ("2000-01-01T00:00:00Z", True),
    ("1999-12-31T23:59:59.999999Z", False),
    ("1999-12-31T19:00:00-05:00", True),
    ("2025-06-01T12:05:00Z", True),
    ("2025-06-01T14:05:00+02:00", True),
    ("2025-06-01T12:05:00.000001Z", False),
])
def test_timestamp_bounds_use_utc_and_five_minute_allowance(
    client, session, monkeypatch, instant, accepted,
):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return WHEN.astimezone(tz) if tz else WHEN.replace(tzinfo=None)

    monkeypatch.setattr(reviews_router, "datetime", FrozenDatetime)
    question = _question(session, make_course(client)["id"])
    review = {**item(question.id, WHEN), "reviewed_at": instant}
    response = client.post("/reviews", json={"reviews": [review]}, headers=headers("review"))
    assert response.status_code == (200 if accepted else 422), response.text
    logs = _logs(session, question.id)
    if accepted:
        assert logs[0]["reviewed_at"] == datetime.fromisoformat(instant).astimezone(UTC).replace(tzinfo=None)
    else:
        assert logs == []
        assert state_values(session, question.id) == asdict(CardState())


def test_sqlite_write_lock_returns_retryable_503_without_acknowledging_batch(app, client, session, settings):
    question = _question(session, make_course(client)["id"])
    reviews = [item(question.id, WHEN + timedelta(days=n)) for n in (0, 1)]
    before = state_values(session, question.id)

    def short_timeout(dbapi_conn, connection_record, connection_proxy):
        dbapi_conn.execute("PRAGMA busy_timeout=5")

    event.listen(app.state.engine, "checkout", short_timeout)
    try:
        with sqlite3.connect(settings.db_path) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            try:
                response = client.post("/reviews", json={"reviews": reviews}, headers=headers("review"))
            finally:
                blocker.rollback()
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": {"code": "storage_unavailable", "retryable": True}}
        assert response.headers["Retry-After"] == "1"
        assert _logs(session, question.id) == []
        assert state_values(session, question.id) == before
        assert send(client, reviews) == [_outcome(r, "applied") for r in reviews]
        assert state_values(session, question.id) == _expected((WHEN, 3), (WHEN + timedelta(days=1), 3))
    finally:
        event.remove(app.state.engine, "checkout", short_timeout)


@pytest.mark.parametrize("state_leads_history", [True, False], ids=["state-cutoff", "log-cutoff"])
def test_incomplete_legacy_progress_is_checkpointed_and_rejects_at_or_before_cutoff(
    client, session, state_leads_history,
):
    question = _question(session, make_course(client)["id"])
    history_time = WHEN + timedelta(days=2)
    existing = item(question.id, history_time)
    send(client, [existing])
    last_review = WHEN + timedelta(days=4 if state_leads_history else 0)
    legacy = CardState(stability=23.25, difficulty=7.5, state="review", reps=20, lapses=4,
                       last_review=last_review.replace(tzinfo=None),
                       due=(last_review + timedelta(days=5)).replace(tzinfo=None))
    row = session.get(QuestionState, question.id)
    for name, value in asdict(legacy).items():
        setattr(row, name, value)
    session.commit()
    logs = _logs(session, question.id)
    cutoff = max(history_time, last_review)
    rejected = [item(question.id, cutoff - delta, correct=False)
                for delta in (timedelta(), timedelta(microseconds=1))]
    for review in rejected:
        assert send(client, [review]) == [_outcome(review, "conflict", "legacy_before_checkpoint")]
        assert state_values(session, question.id) == asdict(legacy)
        assert _logs(session, question.id) == logs
        assert session.get(ReviewLog, review["id"]) is None

    base = session.get(ReviewReplayBase, question.id)
    encoded = {name: value.isoformat() if isinstance(value, datetime) else value
               for name, value in asdict(legacy).items()}
    assert base.reason == "legacy_state_not_reproducible"
    assert base.through_at == cutoff.replace(tzinfo=None)
    assert base.state == encoded
    later = item(question.id, cutoff + timedelta(days=3))
    earlier = item(question.id, cutoff + timedelta(microseconds=1), correct=False)
    assert send(client, [later]) == [_outcome(later, "applied")]
    assert send(client, [earlier]) == [_outcome(earlier, "applied")]
    expected = _expected((cutoff + timedelta(microseconds=1), 1),
                         (cutoff + timedelta(days=3), 3), base=legacy)
    assert state_values(session, question.id) == expected
    assert _logs(session, question.id)[0] == logs[0]
    assert len(_logs(session, question.id)) == 3
    assert send(client, rejected) == [
        _outcome(r, "conflict", "legacy_before_checkpoint") for r in rejected]
    assert state_values(session, question.id) == expected
    session.expire_all()
    assert session.get(ReviewReplayBase, question.id).state == encoded
    assert session.get(ReviewReplayBase, question.id).through_at == cutoff.replace(tzinfo=None)


def test_fsrs_v1_version_weights_and_constants():
    from app.scheduler.fsrs import AGAIN_DELAY, DECAY, DESIRED_RETENTION, FACTOR, MIN_INTERVAL_DAYS

    scheduler = FSRSScheduler()
    assert scheduler.version == FSRS["version"]
    assert list(DEFAULT_WEIGHTS) == FSRS["weights"]
    assert list(scheduler.w) == FSRS["weights"]
    assert DECAY == -0.5
    assert FACTOR == pytest.approx(19 / 81, rel=1e-14)
    assert DESIRED_RETENTION == 0.9
    assert MIN_INTERVAL_DAYS == 1
    assert AGAIN_DELAY == timedelta(minutes=10)


@pytest.mark.parametrize("case", FSRS["schedule"], ids=lambda case: case["name"])
def test_fsrs_v1_known_numeric_transitions_and_input_immutability(case):
    now = datetime.fromisoformat(FSRS["now"])
    values = case["before"].copy()
    if values.get("state", "new") != "new" and "last_review" not in values:
        values["last_review"] = now - timedelta(days=case["elapsed_days"])
    state = CardState(**values)
    before = asdict(state)
    scheduled = FSRSScheduler().schedule(state, case["rating"], now)
    expected = case["expected"].copy()
    expected["due"] = now + timedelta(seconds=expected.pop("due_seconds"))
    expected["last_review"] = now
    actual = asdict(scheduled)
    for name in ("stability", "difficulty"):
        assert actual.pop(name) == pytest.approx(expected.pop(name), rel=1e-12, abs=1e-14)
    assert actual == expected
    assert scheduled is not state
    assert asdict(state) == before


@pytest.mark.parametrize("case", FSRS["retrievability"], ids=lambda case: f"s{case['stability']}-t{case['elapsed_days']}")
def test_fsrs_v1_known_retrievability(case):
    assert FSRSScheduler().retrievability(case["stability"], case["elapsed_days"]) == pytest.approx(
        case["expected"], rel=1e-12, abs=1e-14)


@pytest.mark.parametrize("stability", [0, 0.01, 0.2121, 2.5, 3.5, 10, 36500])
def test_fsrs_v1_interval_at_ninety_percent_retention(stability):
    assert FSRSScheduler().interval_days(stability) == pytest.approx(stability, rel=1e-14)


@pytest.mark.parametrize("rating", [-1, 0, 5, 100])
def test_fsrs_rejects_invalid_rating_without_mutating_state(rating):
    state = CardState()
    with pytest.raises(ValueError, match="rating inválido"):
        FSRSScheduler().schedule(state, rating, WHEN.replace(tzinfo=None))
    assert state == CardState()


@pytest.mark.parametrize("count", [0, 18, 20])
def test_fsrs_rejects_wrong_weight_count(count):
    with pytest.raises(ValueError, match="19 pesos"):
        FSRSScheduler(weights=(1.0,) * count)


def test_replay_refuses_unavailable_scheduler_version():
    base = CardState(stability=10, difficulty=5, reps=4, state="review")
    before = asdict(base)
    log = ReviewLog(id=str(uuid4()), question_id=str(uuid4()), rating="good", correct=True,
                    elapsed_ms=6000, reviewed_at=WHEN.replace(tzinfo=None),
                    scheduler_version="bitacora-fsrs-unknown")
    with pytest.raises(ValueError, match="versión histórica de Scheduler no disponible"):
        replay_logs([log], FSRSScheduler(), base)
    assert asdict(base) == before
