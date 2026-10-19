"""Plan diario reproducible: FSRS, cuotas reales y reparto por pesos sin inanición."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from fractions import Fraction
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Course, Question, QuestionState, ReviewGroup, ReviewLog
from .mcq import is_valid_mcq
from .questions import review_state_is_valid


def local_day_bounds(now, timezone_name):
    tz = ZoneInfo(timezone_name)
    day = now.astimezone(tz).date()
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    return day, start, end


def daily_usage(session, settings, now):
    day, start, end = local_day_bounds(now, settings.user_timezone)
    reviews = session.scalar(select(func.count()).select_from(ReviewLog).where(
        ReviewLog.reviewed_at >= start, ReviewLog.reviewed_at < end))
    firsts = select(ReviewLog.question_id, func.min(ReviewLog.reviewed_at).label("first_at")).group_by(ReviewLog.question_id).subquery()
    new = session.scalar(select(func.count()).select_from(firsts).where(firsts.c.first_at >= start, firsts.c.first_at < end))
    return day, reviews, new


def weighted_group_at(weights: dict[int, float], index: int) -> int:
    """Enésimo evento de los streams k/peso, k=1,2,...; desempate por ID.

    Se saltan los eventos anteriores a index/suma_pesos mediante aritmética
    racional. Quedan como máximo len(weights)+1 pasos, incluso tras muchos días.
    """
    exact = {key: Fraction(str(value)) for key, value in weights.items()}
    total = sum(exact.values())
    counts = {key: int(index * value // total) for key, value in exact.items()}
    remaining = index - sum(counts.values()) + 1
    for _ in range(remaining):
        chosen = min(exact, key=lambda key: (Fraction(counts[key] + 1) / exact[key], key))
        counts[chosen] += 1
    return chosen


@dataclass
class Candidate:
    question: Question
    course: Course
    state: QuestionState
    is_new: bool
    retrievability: float | None


def select_candidates(candidates, groups, budget, new_budget, absolute_slot):
    selected = []
    last_course = {}
    for is_new in (False, True):
        pools = {}
        for candidate in candidates:
            if candidate.is_new == is_new:
                pools.setdefault(candidate.course.review_group_id, []).append(candidate)
        while pools and len(selected) < budget and (not is_new or new_budget > 0):
            group_id = weighted_group_at({key: groups[key].weight for key in pools}, absolute_slot + len(selected))
            pool = pools[group_id]
            alternatives = [c for c in pool if c.course.id != last_course.get(group_id)] or pool
            chosen = min(alternatives, key=lambda c: (
                c.retrievability if c.retrievability is not None else 1,
                c.state.due or datetime.max, c.course.id, c.question.id))
            selected.append(chosen)
            pool.remove(chosen)
            last_course[group_id] = chosen.course.id
            if not pool:
                del pools[group_id]
            if is_new:
                new_budget -= 1
    return selected


def build_daily_plan(session: Session, settings, scheduler, *, now=None, limit=100,
                     course_slugs=None, group_ids=None, manual=False):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    courses = list(session.scalars(select(Course).order_by(Course.id)))
    groups = {g.id: g for g in session.scalars(select(ReviewGroup))}
    if course_slugs and set(course_slugs) - {c.slug for c in courses}:
        raise LookupError("asignatura desconocida")
    if group_ids and set(group_ids) - groups.keys():
        raise LookupError("grupo desconocido")
    if manual and not (course_slugs or group_ids):
        raise ValueError("la selección manual exige asignaturas o grupos explícitos")
    eligible = {c.id: c for c in courses if
                (not course_slugs or c.slug in course_slugs) and
                (not group_ids or c.review_group_id in group_ids) and
                (manual or groups[c.review_group_id].enabled)}
    naive_now = now.replace(tzinfo=None)
    candidates = []
    for question, state in session.execute(select(Question, QuestionState).join(
        QuestionState, QuestionState.question_id == Question.id).where(Question.status == "active", Question.type == "mcq")):
        if question.course_id not in eligible or not is_valid_mcq(question.payload, settings):
            continue
        if not review_state_is_valid(state):
            continue
        if state.due is not None and state.due > naive_now:
            continue
        is_new = state.state == "new" and state.reps == 0 and state.last_review is None
        if not is_new and (state.due is None or state.due > naive_now):
            continue
        elapsed = max(0.0, (naive_now - state.last_review).total_seconds() / 86400) if state.last_review else 0.0
        r = None if is_new else scheduler.retrievability(state.stability, elapsed)
        candidates.append(Candidate(question, eligible[question.course_id], state, is_new, r))
    day, reviews, new = daily_usage(session, settings, now)
    budget = max(0, settings.daily_question_budget - reviews)
    new_budget = max(0, settings.new_questions_per_day - new)
    chosen = select_candidates(candidates, groups, min(limit, budget), new_budget,
                               day.toordinal() + reviews)
    return {"candidates": chosen, "generated_at": now, "local_date": day,
            "timezone": settings.user_timezone, "reviews_today": reviews, "new_answered_today": new,
            "daily_budget_remaining": budget, "new_budget_remaining": new_budget,
            "group_quotas": dict(Counter(c.course.review_group_id for c in chosen))}
