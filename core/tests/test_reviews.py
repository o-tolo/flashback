from datetime import datetime, timedelta, timezone

from flashback_core.models import Question, QuestionState
from flashback_core.scheduler.base import CardState
from flashback_core.scheduler.fsrs import FSRSScheduler
from tests.conftest import headers, make_course

NOW = datetime(2026, 10, 1, 12, 0, 0)


def test_nueva_good_va_a_review():
    s = FSRSScheduler().schedule(CardState(), 3, NOW)
    assert s.state == "review"
    assert s.stability > 0
    assert 1 <= s.difficulty <= 10
    assert s.due >= NOW + timedelta(days=1)


def test_again_relearning_y_due_inmediato():
    s = FSRSScheduler().schedule(CardState(), 1, NOW)
    assert s.state == "learning"
    assert s.lapses == 1
    assert s.due - NOW < timedelta(hours=1)


def test_easy_intervalo_mayor_que_good():
    sched = FSRSScheduler()
    base = CardState(stability=2.0, difficulty=5.0, state="review",
                     reps=1, last_review=NOW - timedelta(days=2))
    good = sched.schedule(base, 3, NOW)
    easy = sched.schedule(base, 4, NOW)
    assert easy.stability > good.stability


def test_fallo_reduce_estabilidad():
    sched = FSRSScheduler()
    base = CardState(stability=10.0, difficulty=5.0, state="review",
                     reps=5, last_review=NOW - timedelta(days=5))
    s = sched.schedule(base, 1, NOW)
    assert s.stability < base.stability
    assert s.state == "relearning"


def _question(session, course_id):
    q = Question(course_id=course_id, payload={
        "statement": "¿Qué es un grafo?", "answer": "G = (V, E)",
        "distractors": ["a", "b", "c"], "explanation": "",
    })
    session.add(q)
    session.flush()
    session.add(QuestionState(question_id=q.id))
    session.commit()
    return q


def _review(qid, correct=True, elapsed_ms=6000, rid="11111111-1111-1111-1111-111111111111"):
    return {
        "id": rid, "question_id": qid, "correct": correct,
        "elapsed_ms": elapsed_ms,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }


def test_reviews_batch_e_idempotente(client, session):
    course = make_course(client)
    q = _question(session, course["id"])
    body = {"reviews": [_review(q.id)]}

    resp = client.post("/reviews", json=body, headers=headers("review"))
    assert resp.status_code == 200
    assert resp.json()["outcomes"][0]["status"] == "applied"

    resp = client.post("/reviews", json=body, headers=headers("review"))  # reintento
    assert resp.json()["outcomes"][0]["status"] == "duplicate"
    session.expire_all()
    assert session.get(QuestionState, q.id).reps == 1  # no doble aplicación


def test_mapeo_rating(client, session):
    course = make_course(client)
    cases = [
        (False, 6000, "again"),
        (True, 13000, "hard"),
        (True, 6000, "good"),
        (True, 2000, "easy"),
    ]
    for i, (correct, elapsed, expected) in enumerate(cases):
        q = _question(session, course["id"])
        body = {"reviews": [_review(q.id, correct, elapsed,
                                    rid=f"22222222-2222-2222-2222-22222222222{i}")]}
        client.post("/reviews", json=body, headers=headers("review"))
        session.expire_all()
        from flashback_core.models import ReviewLog
        log = session.get(ReviewLog, f"22222222-2222-2222-2222-22222222222{i}")
        assert log.rating == expected


def test_pregunta_desconocida(client):
    body = {"reviews": [_review("33333333-3333-3333-3333-333333333333")]}
    resp = client.post("/reviews", json=body, headers=headers("review"))
    assert resp.json()["outcomes"][0]["status"] == "unknown_question"


def test_racha(client, session, settings):
    settings.daily_review_goal = 1
    course = make_course(client)
    q = _question(session, course["id"])
    assert client.get("/stats/streak", headers=headers("review")).json()["streak"] == 0

    for days_ago, rid in [(1, "44444444-4444-4444-4444-444444444441"),
                          (0, "44444444-4444-4444-4444-444444444442")]:
        reviewed_at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
        client.post("/reviews", json={"reviews": [{
            "id": rid, "question_id": q.id, "correct": True,
            "elapsed_ms": 6000, "reviewed_at": reviewed_at,
        }]}, headers=headers("review"))
    assert client.get("/stats/streak", headers=headers("review")).json()["streak"] == 2
