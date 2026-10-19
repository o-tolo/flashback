"""F2 acceptance: a restartable dictionary client, historical pages and real writers."""

import base64
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.main import create_app
from app.models import Course, Question, QuestionState, ReviewGroup, ReviewLog, SyncMeta, Tag
from app.scheduler.base import CardState
from app.scheduler.fsrs import FSRSScheduler
from app.services.mcq import is_valid_mcq
from app.services.projection import projection_path
from tests.conftest import TOKENS, headers, make_course
from tests.test_integrity import PAYLOAD, question_for, setup_document, upload, write_projection
from tests.test_judges import judge, revert


STATE_KEYS = {"stability", "difficulty", "due", "state", "reps", "lapses", "last_review"}
PUBLIC_KEYS = {
    "course": {"id", "slug", "name", "description", "review_group_id", "tags", "created_at", "updated_at"},
    "review_group": {"id", "name", "weight", "enabled", "created_at", "updated_at"},
    "question": {"id", "course_id", "type", "payload", "status", "state"},
}
PARAMETER_KEYS = {
    "scheduler_version", "weights", "desired_retention", "user_timezone",
    "new_questions_per_day", "daily_question_budget", "daily_review_goal",
    "distractors_shown", "selection_version", "offline_rescheduling",
}


class Replica:
    """Keep deletion revisions even after removing their data from the local catalog."""

    def __init__(self):
        self.data = {}
        self.versions = {}

    def apply(self, page):
        for record in page["records"]:
            key = (record["entity"], record["id"])
            if record["revision"] <= self.versions.get(key, -1):
                continue
            self.versions[key] = record["revision"]
            if record["deleted"]:
                self.data.pop(key, None)
            else:
                self.data[key] = deepcopy(record["data"])


def stamp(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical(session, settings):
    """Read the public projection from domain tables, never from the change feed/DTOs."""
    session.expire_all()
    result = {}
    for group in session.scalars(select(ReviewGroup)):
        result[("review_group", str(group.id))] = {
            "id": group.id, "name": group.name, "weight": group.weight, "enabled": group.enabled,
            "created_at": stamp(group.created_at), "updated_at": stamp(group.updated_at),
        }
    for course in session.scalars(select(Course)):
        result[("course", str(course.id))] = {
            "id": course.id, "slug": course.slug, "name": course.name,
            "description": course.description, "review_group_id": course.review_group_id,
            "tags": sorted(tag.name for tag in course.tags),
            "created_at": stamp(course.created_at), "updated_at": stamp(course.updated_at),
        }
    for question in session.scalars(select(Question)):
        state = session.get(QuestionState, question.id)
        if (question.status != "active" or question.type != "mcq" or state is None
                or not is_valid_mcq(question.payload, settings)):
            continue
        result[("question", question.id)] = {
            "id": question.id, "course_id": question.course_id, "type": "mcq", "status": "active",
            "payload": {key: deepcopy(question.payload.get(key, "")) for key in PAYLOAD},
            "state": {key: stamp(getattr(state, key)) if key in {"due", "last_review"}
                      else getattr(state, key) for key in STATE_KEYS},
        }
    return result


def page(client, kind, cursor=None, limit=2, role="review"):
    params = {"limit": limit}
    if cursor is not None:
        params["cursor"] = cursor
    response = client.get(f"/sync/{kind}", params=params, headers=headers(role))
    assert response.status_code == 200, response.text
    value = response.json()
    assert set(value) == {"protocol_version", "records", "next_cursor", "has_more",
                          "changes_cursor", "parameters", "daily_usage", "generated_at"}
    assert value["protocol_version"] == 1
    assert set(value["parameters"]) == PARAMETER_KEYS
    assert value["parameters"]["offline_rescheduling"] is False
    assert datetime.fromisoformat(value["generated_at"]).utcoffset() == timedelta(0)
    assert len(value["records"]) <= limit
    revisions = [record["revision"] for record in value["records"]]
    assert revisions == sorted(set(revisions))
    for record in value["records"]:
        assert set(record) == {"entity", "id", "revision", "deleted", "data"}
        assert type(record["revision"]) is int and record["revision"] > 0
        assert isinstance(record["id"], str)
        if record["deleted"]:
            assert record["data"] is None
            assert kind == "changes"
            continue
        data = record["data"]
        assert set(data) == PUBLIC_KEYS[record["entity"]]
        assert str(data["id"]) == record["id"]
        if record["entity"] == "question":
            assert set(data["payload"]) == set(PAYLOAD)
            assert set(data["state"]) == STATE_KEYS
    if value["has_more"]:
        assert value["next_cursor"] != cursor
        assert value["changes_cursor"] is None
    else:
        assert value["changes_cursor"]
    return value


def download(client, replica, kind, cursor=None, limit=2):
    pages = []
    for _ in range(250):
        current = page(client, kind, cursor, limit)
        pages.append(current)
        replica.apply(current)
        replica.apply(current)  # duplicate delivery never changes meaning
        if not current["has_more"]:
            return current["changes_cursor"], pages
        cursor = current["next_cursor"]
    pytest.fail("pagination did not terminate")


def reconcile(client, session, settings, replica, cursor):
    cursor, pages = download(client, replica, "changes", cursor)
    expected = canonical(session, settings)
    # SQLite JSON renders REALs with fewer digits than Python's binary64 repr.
    # Dates, counters, payloads and membership must still match exactly.
    for (entity, _), data in expected.items():
        if entity == "question":
            for name in ("stability", "difficulty"):
                data["state"][name] = pytest.approx(data["state"][name], rel=1e-12, abs=1e-14)
        elif entity == "review_group":
            data["weight"] = pytest.approx(data["weight"], rel=1e-12, abs=1e-14)
    assert replica.data == expected
    return cursor, pages


def add_question(session, course_id, **kwargs):
    question = Question(course_id=course_id, payload=dict(PAYLOAD), **kwargs)
    session.add(question)
    session.flush()
    session.add(QuestionState(question_id=question.id))
    session.commit()
    return question


def test_bootstrap_keeps_initial_payload_and_deleted_rows_between_pages(client, session, settings):
    course = make_course(client)
    edited, deleted, untouched = [add_question(session, course["id"]) for _ in range(3)]
    deleted_id = deleted.id
    initial = canonical(session, settings)
    replica = Replica()
    first = page(client, "bootstrap", limit=1)
    replica.apply(first)
    assert first["has_more"]
    # Persist local dictionaries and continuation token before the process dies.
    replica = deepcopy(replica)
    cursor = first["next_cursor"]
    historical_cursor = cursor
    records = list(first["records"])
    for index in range(30):
        edited.payload = {**PAYLOAD, "statement": f"Edit committed between pages {index}"}
        if index == 0:
            session.execute(text("DELETE FROM questions WHERE id=:id"), {"id": deleted_id})
        session.commit()
        add_question(session, course["id"])
        current = page(client, "bootstrap", cursor, limit=1)
        retry = page(client, "bootstrap", cursor, limit=1)
        assert {k: v for k, v in current.items() if k != "generated_at"} == {
            k: v for k, v in retry.items() if k != "generated_at"}
        records.extend(current["records"])
        replica.apply(current)
        replica.apply(retry)
        if not current["has_more"]:
            break
        cursor = current["next_cursor"]
    else:
        pytest.fail("bootstrap follows moving writes instead of its original watermark")
    assert len(records) == len({(r["entity"], r["id"]) for r in records}) == len(initial)
    assert replica.data == initial  # compare the fixed snapshot BEFORE fetching changes
    assert ("question", deleted_id) in replica.data
    assert replica.data[("question", edited.id)]["payload"] == PAYLOAD
    assert canonical(session, settings) != initial
    _, changes = reconcile(client, session, settings, replica, current["changes_cursor"])
    assert any(r["deleted"] and r["id"] == deleted_id for p in changes for r in p["records"])
    assert ("question", untouched.id) in replica.data
    # The historical bootstrap is still readable after all newer versions exist.
    old = Replica()
    old.apply(first)
    download(client, old, "bootstrap", historical_cursor, limit=1)
    assert old.data == initial


def test_interrupted_deltas_tombstones_and_historical_cursors_survive_restart(
    client, session, settings,
):
    course = make_course(client)
    question = add_question(session, course["id"])
    question_id = question.id
    replica = Replica()
    cursor, bootstrap_pages = download(client, replica, "bootstrap", limit=1)
    old_cursor = cursor
    for number in range(12):
        question.payload = {**PAYLOAD, "statement": f"Revision {number}"}
        session.commit()
    session.execute(text("DELETE FROM questions WHERE id=:id"), {"id": question_id})
    session.commit()
    first = page(client, "changes", cursor, limit=1)
    replica.apply(first)
    replica = deepcopy(replica)  # interrupt before persisting next_cursor
    new = add_question(session, course["id"])
    new.payload = {**PAYLOAD, "explanation": "Written while the delta download was interrupted"}
    session.commit()
    repeated = page(client, "changes", cursor, limit=1)
    assert repeated["records"] == first["records"]
    feed_before = list(session.execute(text("SELECT * FROM sync_changes ORDER BY seq")))
    restarted = create_app(settings)
    with TestClient(restarted) as resumed:
        cursor, changes = reconcile(resumed, session, settings, replica, cursor)
        assert ("question", question_id) not in replica.data
        tombstone_version = replica.versions[("question", question_id)]
        assert any(r["deleted"] for p in changes for r in p["records"])
        # Replaying stale upserts in reverse cannot resurrect the physically deleted row.
        for old_page in reversed(bootstrap_pages + changes):
            replica.apply(old_page)
        assert replica.versions[("question", question_id)] == tombstone_version
        assert replica.data == canonical(session, settings)
        _, historic = download(resumed, replica, "changes", old_cursor, limit=1)
        assert sum(len(p["records"]) for p in historic) >= 13
        empty = page(resumed, "changes", cursor)
        assert empty["records"] == [] and not empty["has_more"]
    assert list(session.execute(text("SELECT * FROM sync_changes ORDER BY seq"))) == feed_before
    assert ("question", new.id) in replica.data


def test_courses_tags_groups_states_and_cascades_are_all_captured(client, session, settings):
    course_data = make_course(client)
    question = add_question(session, course_data["id"])
    question_id = question.id
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    course = session.get(Course, course_data["id"])
    group = ReviewGroup(name="Algorithms", weight=2.5)
    session.add(group)
    session.flush()
    course_id, group_id = course.id, group.id
    course.name, course.description, course.review_group_id = "Graph theory", "Updated", group.id
    course.tags.append(Tag(name="theory"))
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("course", str(course.id))]["review_group_id"] == group.id
    assert replica.data[("course", str(course.id))]["tags"] == ["cs", "theory"]
    cs = session.scalars(select(Tag).where(Tag.name == "cs")).one()
    cs.name = "graphs"
    group.enabled, group.weight = False, 3.5
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("course", str(course.id))]["tags"] == ["graphs", "theory"]
    assert replica.data[("review_group", str(group.id))]["enabled"] is False
    course.tags.remove(cs)
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("course", str(course.id))]["tags"] == ["theory"]
    session.execute(text("DELETE FROM tags WHERE name='theory'"))
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("course", str(course.id))]["tags"] == []
    for status in ("suspended", "active"):
        question.status = status
        session.commit()
        cursor, _ = reconcile(client, session, settings, replica, cursor)
        assert (("question", question_id) in replica.data) == (status == "active")
    session.execute(text("DELETE FROM question_states WHERE question_id=:id"), {"id": question_id})
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) not in replica.data
    session.add(QuestionState(question_id=question_id, stability=2.25, difficulty=5.5))
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("question", question_id)]["state"]["stability"] == 2.25
    state = session.get(QuestionState, question_id)
    state.stability = 4.5
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("question", question_id)]["state"]["stability"] == 4.5
    # SQL deletes exercise actual FK cascades, rather than ORM delete-orphan behavior.
    session.execute(text("DELETE FROM courses WHERE id=:id"), {"id": course_id})
    session.commit()
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("course", str(course_id)) not in replica.data
    assert ("question", question_id) not in replica.data
    session.execute(text("DELETE FROM review_groups WHERE id=:id"), {"id": group_id})
    session.commit()
    reconcile(client, session, settings, replica, cursor)
    assert ("review_group", str(group_id)) not in replica.data


def test_trigger_changes_rollback_and_uncommitted_rows_are_not_downloadable(client, session, settings):
    course = make_course(client)
    question = add_question(session, course["id"])
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    before = canonical(session, settings)
    feed = list(session.execute(text("SELECT * FROM sync_changes ORDER BY seq")))
    session.execute(text("UPDATE courses SET name='Uncommitted' WHERE id=:id"), {"id": course["id"]})
    session.execute(text("UPDATE tags SET name='uncommitted-tag'"))
    session.execute(text("UPDATE review_groups SET weight=99"))
    question.payload = {**PAYLOAD, "statement": "Uncommitted question"}
    session.get(QuestionState, question.id).reps = 99
    session.flush()
    session.execute(text("DELETE FROM questions WHERE id=:id"), {"id": question.id})
    assert session.execute(text("SELECT COUNT(*) FROM sync_changes")).scalar_one() > len(feed)
    assert page(client, "changes", cursor)["records"] == []
    session.rollback()
    assert list(session.execute(text("SELECT * FROM sync_changes ORDER BY seq"))) == feed
    assert canonical(session, settings) == before
    _, pages = reconcile(client, session, settings, replica, cursor)
    assert all(not p["records"] for p in pages)


@pytest.mark.parametrize("delivery", ["chronological", "inverse", "fragmented"])
def test_offline_outbox_duplicates_reconcile_to_chronological_fsrs(client, session, settings, delivery):
    course = make_course(client)
    question, untouched = [add_question(session, course["id"]) for _ in range(2)]
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap", limit=1)
    initial_state = deepcopy(replica.data[("question", question.id)]["state"])
    origin = datetime(2025, 10, 25, 12, tzinfo=timezone.utc)
    reviews = [{
        "id": str(UUID(int=index + 1)), "question_id": question.id,
        "correct": rating != 1, "elapsed_ms": 2000 if rating == 4 else 6000,
        "reviewed_at": (origin + timedelta(days=index)).isoformat(),
    } for index, rating in enumerate((3, 1, 4))]
    # A local question revision is deliberately stale when its answers are sent.
    question.payload = {**PAYLOAD, "explanation": "Edited on Core while client was offline"}
    session.commit()
    ordered = reviews if delivery == "chronological" else list(reversed(reviews))
    batches = [[r, r] for r in ordered] if delivery == "fragmented" else [ordered + [ordered[0]]]
    for batch in batches:
        response = client.post("/reviews", json={"reviews": batch}, headers=headers("review"))
        assert response.status_code == 200, response.text
        seen = set()
        for item, outcome in zip(batch, response.json()["outcomes"], strict=True):
            assert outcome["status"] == ("duplicate" if item["id"] in seen else "applied")
            assert outcome["acknowledged"] is True and outcome["retryable"] is False
            seen.add(item["id"])
    with TestClient(create_app(settings)) as restarted:
        retry = restarted.post("/reviews", json={"reviews": reviews}, headers=headers("review"))
        assert retry.status_code == 200, retry.text
        assert [o["status"] for o in retry.json()["outcomes"]] == ["duplicate"] * 3
        assert replica.data[("question", question.id)]["state"] == initial_state
        reconcile(restarted, session, settings, replica, cursor)
    expected = CardState()
    for index, rating in enumerate((3, 1, 4)):
        expected = FSRSScheduler().schedule(expected, rating, origin + timedelta(days=index))
    expected = {key: stamp(value) if isinstance(value, datetime) else value
                for key, value in asdict(expected).items()}
    for name in ("stability", "difficulty"):
        expected[name] = pytest.approx(expected[name], rel=1e-12, abs=1e-14)
    assert replica.data[("question", question.id)]["state"] == expected
    assert replica.data[("question", untouched.id)]["state"] == initial_state
    assert len(session.scalars(select(ReviewLog)).all()) == 3


@pytest.mark.parametrize("embeddings_up", [False, True])
def test_real_worker_markdown_ingest_rescan_judge_and_revert_writers(
    client, session, settings, embedder, embeddings_up,
):
    settings.judge_qa_sampling = 0
    embedder.up = embeddings_up
    note = "# A\n\nAlpha.\n"
    document = setup_document(client, session, settings, content=note)
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    generated = client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
    assert generated.status_code == 200, generated.text
    claim = client.post("/jobs/claim", json={"worker_id": "mobile-test"}, headers=headers("worker"))
    assert claim.status_code == 200, claim.text
    job_id = claim.json()["job"]["id"]
    result = client.post(f"/jobs/{job_id}/result", headers=headers("worker"), json={
        "worker_id": "mobile-test", "result": {"questions": [PAYLOAD]},
    })
    assert result.status_code == 200, result.text
    question_id = result.json()["outcome"]["created"][0]
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("question", question_id)]["payload"] == PAYLOAD
    path = projection_path(document, settings)
    assert path.exists() and question_id in path.read_text()
    manual_id = str(uuid4())
    blocks = [{"id": question_id, **PAYLOAD, "statement": "Edited through Markdown"},
              {"id": manual_id, **PAYLOAD}]
    write_projection(path, document, blocks)
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == response.json()["imported"] == 1
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert replica.data[("question", question_id)]["payload"]["statement"] == "Edited through Markdown"
    assert ("question", manual_id) in replica.data
    write_projection(path, document, blocks[:1])
    assert client.post("/courses/grafos/sync", headers=headers("admin")).json()["suspended"] == 1
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", manual_id) not in replica.data
    upload(client, note.replace("Alpha", "Changed alpha"))
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) not in replica.data
    upload(client, note)
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) in replica.data
    source = settings.courses_dir / "grafos" / document.relative_path
    source.unlink()
    response = client.post("/admin/rescan", headers=headers("admin"))
    assert response.status_code == 200 and response.json()["documents_gone"] == 1
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) not in replica.data
    source.write_text(note)
    assert client.post("/admin/rescan", headers=headers("admin")).status_code == 200
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) in replica.data
    decision = judge(client, session, session.get(Question, question_id))
    cursor, _ = reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) not in replica.data
    response = revert(client, decision.id)
    assert response.status_code == 200, response.text
    reconcile(client, session, settings, replica, cursor)
    assert ("question", question_id) in replica.data
    assert ("question", manual_id) not in replica.data


@pytest.mark.parametrize("invalid", ["suspended", "stale", "type", "payload", "state"])
def test_no_longer_reviewable_questions_become_tombstones(client, session, settings, invalid):
    question = add_question(session, make_course(client)["id"])
    replica = Replica()
    cursor, _ = download(client, replica, "bootstrap")
    if invalid in {"suspended", "stale"}:
        question.status = invalid
    elif invalid == "type":
        question.type = "unsupported"
    elif invalid == "payload":
        question.payload = {**PAYLOAD, "distractors": ["Only one"]}
    else:
        session.execute(text("DELETE FROM question_states WHERE question_id=:id"), {"id": question.id})
    session.commit()
    _, pages = reconcile(client, session, settings, replica, cursor)
    assert ("question", question.id) not in replica.data
    assert any(r["id"] == question.id and r["deleted"] for p in pages for r in p["records"])
    bootstrap = Replica()
    download(client, bootstrap, "bootstrap", limit=1)
    assert bootstrap.data == canonical(session, settings)


def test_empty_filtered_bootstrap_pages_still_advance_and_json_is_public(client, session, settings):
    document = setup_document(client, session, settings)
    for _ in range(3):
        question = question_for(session, document)
        question.status = "suspended"
        session.commit()
    question = question_for(session, document)
    secret = "internal-mobile-sync-secret"
    question.payload = {**PAYLOAD, "token": secret, "jobs": ["not-public"],
                        "embedding": [0.1] * 1024, "path": str(settings.db_path)}
    session.commit()
    replica = Replica()
    _, pages = download(client, replica, "bootstrap", limit=1)
    assert any(not p["records"] and p["has_more"] for p in pages)
    assert replica.data == canonical(session, settings)
    encoded = json.dumps(pages)
    meta = session.get(SyncMeta, 1)
    for value in (*TOKENS, secret, meta.secret, str(settings.data_dir), str(settings.db_path),
                  document.relative_path, "vec_questions", "vec_chunks"):
        assert value not in encoded
    assert replica.data[("question", question.id)]["payload"] == PAYLOAD


@pytest.mark.parametrize("role,expected", [("review", 200), ("admin", 200), ("sync", 403),
                                         ("worker", 403), (None, 401)])
@pytest.mark.parametrize("kind", ["bootstrap", "changes"])
def test_sync_role_permissions(client, role, expected, kind):
    cursor = page(client, "bootstrap")["changes_cursor"]
    response = client.get(f"/sync/{kind}", params={"cursor": cursor} if kind == "changes" else {},
                          headers=headers(role) if role else {})
    assert response.status_code == expected, response.text


@pytest.mark.parametrize("limit", ["0", "-1", "501", "1.5", "false", "not-an-integer"])
@pytest.mark.parametrize("kind", ["bootstrap", "changes"])
def test_sync_rejects_invalid_page_limits(client, kind, limit):
    cursor = page(client, "bootstrap")["changes_cursor"]
    response = client.get(f"/sync/{kind}", params={"limit": limit, "cursor": cursor}, headers=headers("review"))
    assert response.status_code == 422, response.text


def test_cursor_validation_tampering_wrong_kind_and_limit_boundary(client):
    bootstrap = page(client, "bootstrap", limit=500)
    delta_cursor = bootstrap["changes_cursor"]
    assert page(client, "changes", delta_cursor, limit=500)["records"] == []
    assert client.get("/sync/changes", headers=headers("review")).status_code == 422
    for kind, wrong_cursor in (("bootstrap", delta_cursor), ("changes", bootstrap["next_cursor"])):
        response = client.get(f"/sync/{kind}", params={"cursor": wrong_cursor}, headers=headers("review"))
        assert response.status_code == 400
        assert response.json()["detail"] == {"code": "invalid_cursor", "bootstrap_required": True}
    body, signature = delta_cursor.split(".")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    data["after"] += 1
    forged = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=") + "." + signature
    for invalid in ("bad", "e30.invalid", forged, delta_cursor[:-1] + ("0" if delta_cursor[-1] != "0" else "1")):
        response = client.get("/sync/changes", params={"cursor": invalid}, headers=headers("review"))
        assert response.status_code == 400, response.text
    for kind in ("bootstrap", "changes"):
        response = client.get(f"/sync/{kind}", params={"cursor": "x" * 2049}, headers=headers("review"))
        assert response.status_code == 422


@pytest.mark.parametrize("field,value", [("user_timezone", "UTC"), ("daily_question_budget", 51),
                                         ("distractors_shown", 4), ("daily_review_goal", 21)])
def test_configuration_change_invalidates_both_cursor_kinds_with_410(
    client, session, settings, monkeypatch, field, value,
):
    add_question(session, make_course(client)["id"])
    start = page(client, "bootstrap", limit=1)
    cursor, _ = download(client, Replica(), "bootstrap", start["next_cursor"])
    monkeypatch.setattr(settings, field, value)
    for kind, old_cursor in (("bootstrap", start["next_cursor"]), ("changes", cursor)):
        response = client.get(f"/sync/{kind}", params={"cursor": old_cursor}, headers=headers("review"))
        assert response.status_code == 410, response.text
        assert response.json()["detail"] == {"code": "cursor_obsolete", "bootstrap_required": True}
    assert page(client, "bootstrap")["parameters"][field] == value


def test_new_store_epoch_requires_bootstrap(client, session):
    start = page(client, "bootstrap")
    session.get(SyncMeta, 1).epoch = str(uuid4())
    session.commit()
    for kind, old_cursor in (("bootstrap", start["next_cursor"]), ("changes", start["changes_cursor"])):
        response = client.get(f"/sync/{kind}", params={"cursor": old_cursor}, headers=headers("review"))
        assert response.status_code == 410, response.text
