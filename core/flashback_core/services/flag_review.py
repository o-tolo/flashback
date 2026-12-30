"""Agrupación y resolución de marcas del usuario."""

import logging

from sqlalchemy import select, text

from ..models import DocumentChunk, Job, Question, QuestionFlag, Verification, utcnow
from .verification import fragment, question_input
from .dedup import insert_question_vector
from .projection import project_document_questions

logger = logging.getLogger(__name__)


def activate(session, question, chunk, settings, embedder, refresh=False):
    """Publica y repara el vector cuando falta o cambió el enunciado."""
    existing = session.execute(text("SELECT rowid FROM vec_questions WHERE question_id=:qid"),
                               {"qid": question.id}).first()
    if refresh and existing:
        session.execute(text("DELETE FROM vec_questions WHERE question_id=:qid"), {"qid": question.id})
        existing = None
    if not existing:
        question.embedded_at = None
        vectors = embedder.embed([question.payload["statement"]])
        if vectors:
            insert_question_vector(session, question.id, vectors[0])
            question.embedded_at = utcnow()
    question.status = "active"
    session.flush()
    project_document_questions(session, chunk.document, settings)


def force_flag_batch(session, settings):
    """Agrupa las marcas elegibles; el llamador controla la transacción."""
    session.flush()
    flags = list(session.scalars(select(QuestionFlag).where(
        QuestionFlag.status == "pending", QuestionFlag.batch_job_id.is_(None), QuestionFlag.kind == "wrong"
    ).order_by(QuestionFlag.flagged_at, QuestionFlag.id)))
    open_questions = set(session.scalars(select(QuestionFlag.question_id).join(
        Job, Job.id == QuestionFlag.batch_job_id).where(
        QuestionFlag.status == "pending", Job.status.in_(("pending", "claimed", "failed")))))
    for running in session.scalars(select(Job).where(Job.type.in_(("fix_question", "verify_questions")),
                                                   Job.status.in_(("pending", "claimed", "failed")),
                                                   Job.invalidated_at.is_(None))):
        if running.type == "fix_question" and running.payload.get("origin") == "flag":
            open_questions.update(q["id"] for q in running.payload["questions"])
        elif running.type == "verify_questions" and running.payload.get("flag_fix"):
            open_questions.update(q["id"] for q in running.payload["questions"])
    selected, questions = [], {}
    for flag in flags:
        question = session.get(Question, flag.question_id)
        if question is None or question.status != "flagged" or question.id in open_questions:
            continue
        chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
        if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
            continue
        selected.append(flag)
        questions[question.id] = {"id": question.id, **{key: question.payload.get(key, "" if key != "distractors" else []) for key in
                                   ("statement", "answer", "distractors", "explanation")},
                                  "fragment": fragment(chunk)}
    if not selected:
        return None
    job = Job(type="verify_flagged", profile="verify", priority=settings.priority_manual,
              payload={"questions": list(questions.values()), "flag_ids": [flag.id for flag in selected]})
    session.add(job)
    session.flush()
    for flag in selected:
        flag.batch_job_id = job.id
    session.flush()
    return job


def maybe_flag_batch(session, settings):
    session.flush()
    count = len(list(session.scalars(select(QuestionFlag.id).where(
        QuestionFlag.status == "pending", QuestionFlag.batch_job_id.is_(None), QuestionFlag.kind == "wrong"))))
    return force_flag_batch(session, settings) if count >= settings.flag_batch_size else None


def process_flag_review(session, job, output, settings, embedder, run):
    outcomes = {"activated": [], "fix_jobs": [], "ignored": []}
    snapshots = {q["id"]: q for q in job.payload["questions"]}
    for item in output["items"]:
        question = session.get(Question, item["id"])
        snapshot = snapshots[item["id"]]
        chunk = session.get(DocumentChunk, question.chunk_id) if question and question.chunk_id else None
        if (question is None or question.status != "flagged" or chunk is None or chunk.retired_at is not None
                or chunk.document.deleted_at is not None or fragment(chunk) != snapshot["fragment"]
                or any(question.payload.get(k) != snapshot[k] for k in ("statement", "answer", "distractors", "explanation"))):
            logger.warning("Veredicto de marca tardío ignorado para %s", item["id"])
            outcomes["ignored"].append(item["id"])
            continue
        flags = list(session.scalars(select(QuestionFlag).where(
            QuestionFlag.question_id == question.id, QuestionFlag.status == "pending", QuestionFlag.kind == "wrong",
            (QuestionFlag.batch_job_id == job.id) | QuestionFlag.batch_job_id.is_(None))))
        if not any(f.batch_job_id == job.id for f in flags):
            logger.warning("Veredicto de marca ya aplicado para %s", item["id"])
            outcomes["ignored"].append(item["id"])
            continue
        for flag in flags:
            flag.status = "accepted" if item["user_right"] else "rejected"
            session.add(Verification(target_kind="flag", target_id=flag.id,
                                     verdict="bad" if item["user_right"] else "ok",
                                     user_right=item["user_right"], category=item["c"],
                                     reviewer=f"{run.backend}:{run.model}", run_id=run.id, job_id=job.id))
        if not item["user_right"]:
            question.flag_rejections += 1
            activate(session, question, chunk, settings, embedder)
            outcomes["activated"].append(question.id)
        elif settings.verify_fix_rounds <= 0:
            question.status = "retired"
        else:
            fix = Job(type="fix_question", profile="generate", course_id=question.course_id, chunk_id=chunk.id,
                      parent_job_id=job.id, priority=settings.priority_manual,
                      payload={"fragment": fragment(chunk), "questions": [{**question_input(question), "category": item["c"]}],
                               "verifier_note": output["journal_entry"], "round": 0, "origin": "flag"})
            session.add(fix)
            session.flush()
            outcomes["fix_jobs"].append(fix.id)
    return outcomes
