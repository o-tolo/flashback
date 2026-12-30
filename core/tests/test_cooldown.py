"""weighted-finish-v4: lo repasado hace menos de 24 h (un fallo vuelve a vencer a los 10 min) solo rellena al final de la cola."""

from datetime import datetime, timedelta
from uuid import UUID

import pytest

from flashback_core.models import Course, Question, QuestionState, ReviewGroup
from flashback_core.services import planning
from tests.test_graph_unlock import NOW, PAST, FUTURE, course, ids, node, plan

NAIVE_NOW = NOW.replace(tzinfo=None)
V4, V3 = "weighted-finish-v4", "weighted-finish-v3"


def ago(**delta):
    return NAIVE_NOW - timedelta(**delta)


def cand(number, *, new=False, r=0.5, last=None, due=None):
    """Candidata suelta de la asignatura 11 (grupo 1) para probar `select_candidates` sin base de datos."""
    owner = Course(id=11, review_group_id=1)
    state = QuestionState(due=due if due is not None else (None if new else ago(minutes=1)))
    return planning.Candidate(Question(id=str(UUID(int=number))), owner, state, new, None if new else r, last)


GROUPS = {1: ReviewGroup(id=1, weight=1)}


def pick(candidates, version=V4, budget=10, new_budget=10):
    chosen = planning.select_candidates(candidates, GROUPS, budget, new_budget, 0, version, NAIVE_NOW)
    return [int(UUID(c.question.id)) for c in chosen]


# ---------------------------------------------------------------------------------------------------------------------
# select_candidates
# ---------------------------------------------------------------------------------------------------------------------

def test_a_recent_failure_goes_after_due_reviews_and_new_questions():
    failed = cand(1, r=0.98, last=ago(hours=1))  # recuerdo alto (repasada hace nada), pero vencida: en v3 va antes que las nuevas
    review, fresh = cand(2, r=0.8, last=ago(days=3)), cand(3, new=True)
    assert pick([failed, review, fresh], V3) == [2, 1, 3]
    assert pick([failed, review, fresh]) == [2, 3, 1]


def test_cooled_questions_fill_the_queue_when_nothing_else_is_left_oldest_first():
    newest, oldest, middle = cand(1, last=ago(hours=1)), cand(2, last=ago(hours=20)), cand(3, last=ago(hours=5))
    assert pick([newest, oldest, middle]) == [2, 3, 1]  # no se excluyen: salen, de la más antigua a la más reciente


def test_the_budget_is_spent_on_normal_candidates_before_cooled_ones():
    normal = cand(1, last=ago(days=2))
    cooled = [cand(2, last=ago(hours=2)), cand(3, last=ago(hours=9))]
    assert pick([*cooled, normal], budget=2) == [1, 3]


def test_cooled_questions_do_not_use_the_new_question_quota():
    fresh = [cand(1, new=True), cand(2, new=True)]
    cooled = cand(3, last=ago(hours=1))
    assert pick([*fresh, cooled], new_budget=1) == [1, 3]


def test_the_window_is_sliding_and_exactly_24_hours_is_no_longer_cooled():
    assert pick([cand(1, r=0.9, last=ago(hours=23, minutes=59)), cand(2, r=0.1, last=ago(days=1))]) == [2, 1]
    assert pick([cand(1, r=0.9, last=ago(hours=24)), cand(2, r=0.1, last=ago(days=3))]) == [2, 1]  # a las 24 h ya compite por recuerdo
    assert pick([cand(1, r=0.1, last=ago(hours=24)), cand(2, r=0.9, last=ago(days=3))]) == [1, 2]


def test_older_versions_ignore_the_cooldown_and_v4_requires_now():
    failed, review = cand(1, r=0.01, last=ago(minutes=30)), cand(2, r=0.8, last=ago(days=3))
    assert pick([failed, review], "weighted-finish-v2") == [1, 2]
    with pytest.raises(ValueError):
        planning.select_candidates([failed], GROUPS, 5, 5, 0, V4)


# ---------------------------------------------------------------------------------------------------------------------
# build_daily_plan
# ---------------------------------------------------------------------------------------------------------------------

def failed_state(**extra):
    """Estado que deja FSRS tras un fallo hace una hora: relearning y vencida desde hace 50 minutos."""
    return {"state": "relearning", "reps": 2, "lapses": 1, "stability": 0.3, "difficulty": 6, "due": ago(minutes=50),
            "last_review": ago(hours=1), "last_correct": False, **extra}


def test_the_plan_puts_a_question_failed_an_hour_ago_after_the_rest(session, settings, app):
    owner = course(session)
    _, q_failed = node(session, owner, 1, "Fallada", new=False, **failed_state())
    _, q_due = node(session, owner, 2, "Vencida", new=False, unlocked_at=PAST, due=PAST)
    _, q_new = node(session, owner, 3, "Nueva")
    settings.selection_version = V3
    assert ids(plan(session, settings, app)) == [q_due.id, q_failed.id, q_new.id]  # v3: la fallada (vencida) va antes que cualquier nueva
    settings.selection_version = V4
    assert ids(plan(session, settings, app)) == [q_due.id, q_new.id, q_failed.id]


def test_a_failure_from_more_than_a_day_ago_competes_normally(session, settings, app):
    owner = course(session)
    _, q_old = node(session, owner, 1, "Fallada ayer", new=False, **failed_state(last_review=ago(hours=30), due=ago(hours=29)))
    _, q_due = node(session, owner, 2, "Vencida", new=False, unlocked_at=PAST, due=PAST, stability=40)
    assert ids(plan(session, settings, app))[0] == q_old.id


def test_a_parent_made_due_by_a_failed_child_is_cooled_if_it_was_just_reviewed(session, settings, app):
    owner = course(session)
    parent, q_parent = node(session, owner, 1, "Padre", new=False, unlocked_at=PAST, due=FUTURE, last_review=ago(hours=3), last_correct=True)
    _, q_child = node(session, owner, 2, "Hijo", parents=[parent], new=False, unlocked_at=PAST, due=FUTURE,
                      last_review=ago(minutes=5), last_correct=False)
    _, q_other = node(session, owner, 3, "Otra", new=False, unlocked_at=PAST, due=PAST)
    # el hijo falló después del padre: el padre vuelve a ser elegible, pero repasado hace 3 h va después de lo demás
    assert ids(plan(session, settings, app)) == [q_other.id, q_parent.id]


def test_v4_keeps_blocking_new_questions_behind_their_prerequisites(session, settings, app):
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz")
    _, q_child = node(session, owner, 2, "Hijo", parents=[root])
    assert settings.selection_version == V4
    assert ids(plan(session, settings, app)) == [q_root.id]
