"""Métricas de calidad, cobertura y repaso para administración."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..models import Course, Document, DocumentChunk, GenerationRun, Question, QuestionFlag, QuestionState, ReviewLog, Verification
from ..scheduler.fsrs import FSRSScheduler
from .journal import estimate_tokens


def quality_metrics(session):
    """Agrupa por modelo y plantilla de generación; las tasas están entre 0 y 1."""
    rows = {}
    runs = {run.id: run for run in session.scalars(select(GenerationRun))}
    def group(run):
        key = (run.model, run.prompt_id, run.prompt_version)
        if key not in rows:
            rows[key] = {"model": key[0], "prompt_id": key[1], "prompt_version": key[2],
                         "runs": 0, "invalid_runs": 0, "reviewed": 0, "ok": 0,
                         "failure_categories": Counter(), "flags": 0, "flags_reviewed": 0,
                         "flags_user_right": 0, "retired_categories": Counter()}
        return rows[key]
    for run in runs.values():
        if run.kind in ("generate_questions", "fix_question"):
            row = group(run)
            row["runs"] += 1
            row["invalid_runs"] += run.outcome == "invalid"
    questions = {q.id: q for q in session.scalars(select(Question))}
    flags = {f.id: f for f in session.scalars(select(QuestionFlag).where(QuestionFlag.kind == "wrong"))}
    for flag in flags.values():
        q = questions.get(flag.question_id)
        if q and q.run_id in runs:
            group(runs[q.run_id])["flags"] += 1
    latest_category = {}
    for v in session.scalars(select(Verification).order_by(Verification.created_at, Verification.id)):
        flag = flags.get(v.target_id) if v.target_kind == "flag" else None
        q = questions.get(flag.question_id if flag else v.target_id) if v.target_kind in ("question", "flag") else None
        if q is None or q.run_id not in runs:
            continue
        row = group(runs[q.run_id])
        if v.target_kind == "question" and v.reviewer != "core:exact":
            row["reviewed"] += 1
            row["ok"] += v.verdict == "ok"
            if v.verdict == "bad" and v.category:
                row["failure_categories"][v.category] += 1
        elif v.user_right is not None:
            row["flags_reviewed"] += 1
            row["flags_user_right"] += bool(v.user_right)
        if v.category:
            latest_category[q.id] = v.category
    for qid, category in latest_category.items():
        q = questions[qid]
        if q.status == "retired":
            group(runs[q.run_id])["retired_categories"][category] += 1
    for row in rows.values():
        row["ok_rate"] = row["ok"] / row["reviewed"] if row["reviewed"] else None
        row["invalid_rate"] = row["invalid_runs"] / row["runs"] if row["runs"] else None
        row["user_right_rate"] = row["flags_user_right"] / row["flags_reviewed"] if row["flags_reviewed"] else None
        row["failure_categories"] = dict(row["failure_categories"])
        row["retired_categories"] = dict(row["retired_categories"])
    return sorted(rows.values(), key=lambda r: (r["model"], r["prompt_id"], r["prompt_version"]))


def flag_overview(session, settings):
    flags = list(session.scalars(select(QuestionFlag).where(QuestionFlag.kind == "wrong")))
    categories = {}
    by_flag = {f.id: f.question_id for f in flags}
    for v in session.scalars(select(Verification).where(Verification.category.is_not(None)).order_by(Verification.created_at, Verification.id)):
        qid = by_flag.get(v.target_id) if v.target_kind == "flag" else v.target_id if v.target_kind == "question" else None
        if qid:
            categories[qid] = v.category
    retired = list(session.scalars(select(Question).where(Question.status == "retired").order_by(Question.updated_at.desc()).limit(20)))
    return {"pending": sum(f.status == "pending" and f.batch_job_id is None for f in flags),
            "batch_size": settings.flag_batch_size, "accepted": sum(f.status == "accepted" for f in flags),
            "rejected": sum(f.status == "rejected" for f in flags),
            "retired_recent": [{"id": q.id, "statement": q.payload.get("statement"),
                                "category": categories.get(q.id), "updated_at": q.updated_at} for q in retired]}


def reviewer_backend(session):
    run = session.scalar(select(GenerationRun).where(GenerationRun.profile == "verify").order_by(
        GenerationRun.finished_at.desc(), GenerationRun.id.desc()).limit(1))
    return {"backend": run.backend, "model": run.model} if run else None


def coverage_overview(session, settings):
    active = set(session.scalars(select(Question.chunk_id).where(Question.status == "active", Question.chunk_id.is_not(None))))
    result = []
    for course in session.scalars(select(Course).order_by(Course.id)):
        chunks = list(session.scalars(select(DocumentChunk).join(Document).where(
            Document.course_id == course.id, Document.deleted_at.is_(None), DocumentChunk.retired_at.is_(None))))
        covered = [c for c in chunks if c.id in active]
        result.append({"id": course.id, "name": course.name, "slug": course.slug,
                       "total_chunks": len(chunks), "covered_chunks": len(covered),
                       "uncovered_chunks": len(chunks) - len(covered),
                       "tokens": sum(estimate_tokens(c.content) for c in chunks),
                       "covered_tokens": sum(estimate_tokens(c.content) for c in covered)})
    return result


def review_stats(session, settings, days=30):
    if days < 1:
        raise ValueError("days debe ser positivo")
    now = datetime.now(timezone.utc)
    tz = ZoneInfo(settings.user_timezone)
    today = now.astimezone(tz).date()
    start = today - timedelta(days=days - 1)
    start_utc = datetime.combine(start, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    counts = Counter()
    per_question = defaultdict(lambda: [0, 0])
    correct = total = 0
    for log in session.scalars(select(ReviewLog).where(ReviewLog.reviewed_at >= start_utc, ReviewLog.reviewed_at <= now.replace(tzinfo=None))):
        local_date = log.reviewed_at.replace(tzinfo=timezone.utc).astimezone(tz).date()
        counts[local_date] += 1
        total += 1
        correct += bool(log.correct)
        per_question[log.question_id][0] += 1
        per_question[log.question_id][1] += not log.correct
    difficult = []
    for qid, (n, failures) in per_question.items():
        if n >= 3:
            q = session.get(Question, qid)
            if q:
                difficult.append({"id": qid, "statement": q.payload.get("statement", ""), "reviews": n,
                                  "failures": failures, "failure_rate": failures / n})
    difficult.sort(key=lambda x: (-x["failure_rate"], -x["reviews"], x["id"]))
    estimates = []
    scheduler = FSRSScheduler()
    for state in session.scalars(select(QuestionState).join(Question).where(Question.status == "active")):
        if state.last_review is not None and state.stability > 0:
            elapsed = max(0, (now.replace(tzinfo=None) - state.last_review).total_seconds() / 86400)
            estimates.append(scheduler.retrievability(state.stability, elapsed))
    return {"timezone": settings.user_timezone, "days": days,
            "daily": [{"date": (start + timedelta(days=i)).isoformat(), "reviews": counts[start + timedelta(days=i)]} for i in range(days)],
            "reviews": total, "correct": correct, "retention": correct / total if total else None,
            "mean_retrievability": sum(estimates) / len(estimates) if estimates else None,
            "difficult_questions": difficult[:20]}
