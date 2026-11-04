"""El cupo de nuevas no debe eliminar siempre los turnos de grupos pequeños."""

from collections import Counter
from datetime import datetime, timedelta, timezone

from flashback_core.models import Course, ReviewGroup
from flashback_core.scheduler.fsrs import FSRSScheduler
from flashback_core.services.planning import build_daily_plan
from flashback_core.services.questions import create_reviewable_question
from tests.helpers import PAYLOAD


def test_small_group_is_not_starved_when_new_cap_is_below_global_budget(session, settings):
    general = session.get(ReviewGroup, 1)
    general.weight = 99
    minor = ReviewGroup(name="Minoría", weight=1)
    session.add(minor)
    session.flush()
    courses = [Course(slug="major", name="Mayor", review_group_id=1),
               Course(slug="minor", name="Menor", review_group_id=minor.id)]
    session.add_all(courses)
    session.flush()
    for course in courses:
        for _ in range(25):
            create_reviewable_question(session, course_id=course.id, payload=dict(PAYLOAD))
    session.commit()
    settings.daily_question_budget = 50
    settings.new_questions_per_day = 20
    counts = Counter()
    start = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    for day in range(100):
        plan = build_daily_plan(session, settings, FSRSScheduler(), now=start + timedelta(days=day), limit=50)
        assert len(plan["candidates"]) == 20
        counts.update(c.course.review_group_id for c in plan["candidates"])
    assert counts[minor.id] == 20
    assert counts[1] == 1980
