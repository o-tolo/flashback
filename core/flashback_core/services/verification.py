"""Encadena verificación, corrección y publicación de preguntas."""

from sqlalchemy.orm import Session

from ..models import DocumentChunk, Job, Question, Verification, utcnow
from .dedup import check_duplicate, insert_question_vector
from .projection import project_document_questions
from .validation import validate_questions


def fragment(chunk):
    return {"chunk_id": chunk.id, "heading_path": chunk.heading_path,
            "content": chunk.content, "language": chunk.document.language}


def question_input(question):
    return {"id": question.id, **{key: question.payload.get(key, "" if key != "distractors" else []) for key in
            ("statement", "answer", "distractors", "explanation")},
            "length_bias": bool(question.payload.get("length_bias", False))}


def enqueue_verification(session, parent, chunk, questions, candidates, round_number, settings, reverify=False):
    if not questions:
        return None
    job = Job(type="verify_questions", profile="verify", course_id=parent.course_id, chunk_id=chunk.id,
              parent_job_id=parent.id, priority=settings.priority_judge,
              payload={"fragment": fragment(chunk), "questions": [question_input(q) for q in questions],
                       "duplicate_candidates": candidates, "round": round_number, "reverify": reverify})
    session.add(job)
    session.flush()
    return job


def ensure_current(session, job):
    from .results import ResultConflictError
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if (chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None
            or fragment(chunk) != job.payload.get("fragment")):
        raise ResultConflictError("el fragmento de origen ya no está vigente")
    return chunk


def process_verification(session: Session, job, output, settings, embedder, run):
    from .results import ResultConflictError, ResultValidationError
    chunk = ensure_current(session, job)
    ids = [q["id"] for q in job.payload["questions"]]
    received = [item["id"] for item in output["items"]]
    errors = []
    if len(received) != len(ids) or set(received) != set(ids) or len(set(received)) != len(received):
        errors.append("items debe contener todos los ids exactamente una vez")
    for item in output["items"]:
        if item["v"] == "ok" and (item["c"] is not None or item["dup_of"] is not None):
            errors.append("ok requiere categoría y dup_of nulos")
        if item["v"] == "bad" and (item["c"] is None or (item["c"] == "duplicate") != (item["dup_of"] is not None)):
            errors.append("bad requiere categoría y dup_of solo para duplicate")
        if item["c"] == "duplicate":
            allowed = {c["other_id"] for c in job.payload["duplicate_candidates"] if c["question_id"] == item["id"]}
            allowed.update(set(ids) - {item["id"]})
            if item["dup_of"] not in allowed:
                errors.append("dup_of debe identificar un candidato de duplicado")
    if errors:
        raise ResultValidationError("verificación inválida", errors)
    if job.payload.get("flag_fix"):
        return process_flag_fix_verification(session, job, output, settings, embedder, run, chunk)
    questions = {qid: session.get(Question, qid) for qid in ids}
    reverify = bool(job.payload.get("reverify"))
    if reverify:
        # Re-enlace tras editar el Apunte: las preguntas esperan suspendidas por su fragmento antiguo.
        waiting = all(q is not None and q.status == "suspended" and q.source_suspended for q in questions.values())
    else:
        waiting = all(q is not None and q.status == "pending_verification" and q.chunk_id == chunk.id
                      for q in questions.values())
    if not waiting:
        raise ResultConflictError("las preguntas ya no esperan esta verificación")
    round_number = job.payload["round"]
    activated, retired, fixes = [], [], []
    for item in output["items"]:
        question = questions[item["id"]]
        session.add(Verification(target_kind="question", target_id=question.id, verdict=item["v"],
                                 category=item["c"], dup_of=item["dup_of"], reviewer=f"{run.backend}:{run.model}",
                                 run_id=run.id, job_id=job.id))
        if item["v"] == "ok":
            question.status, question.source_suspended = "active", False
            question.chunk_id, question.source_document_id = chunk.id, chunk.document_id
            vectors = embedder.embed([question.payload["statement"]])
            if vectors:
                insert_question_vector(session, question.id, vectors[0])
                question.embedded_at = utcnow()
            activated.append(question.id)
        elif reverify or item["c"] == "duplicate" or round_number >= settings.verify_fix_rounds:
            question.status = "retired"
            retired.append(question.id)
        else:
            fix = Job(type="fix_question", profile="generate", course_id=job.course_id, chunk_id=chunk.id,
                      parent_job_id=job.id, priority=settings.priority_judge,
                      payload={"fragment": fragment(chunk), "question": question_input(question),
                               "category": item["c"], "round": round_number})
            session.add(fix)
            session.flush()
            fixes.append(fix.id)
    if activated:
        project_document_questions(session, chunk.document, settings)
    return {"activated": activated, "retired": retired, "fix_jobs": fixes}


def process_fix(session, job, output, settings, embedder, run):
    from .results import ResultConflictError, ResultValidationError
    chunk = ensure_current(session, job)
    question = session.get(Question, job.payload["question"]["id"])
    if job.payload.get("origin") == "flag":
        return process_flag_fix(session, job, output, settings, embedder, run, chunk, question)
    if question is None or question.status != "pending_verification" or question.chunk_id != chunk.id:
        raise ResultConflictError("la pregunta ya no espera esta corrección")
    if output["result"] == "unfixable":
        if output["question"] is not None:
            raise ResultValidationError("unfixable requiere question nula")
        question.status = "retired"
        return {"retired": question.id}
    if output["question"] is None:
        raise ResultValidationError("fixed requiere question")
    payloads, errors = validate_questions({"questions": [output["question"]], "skipped_reason": None,
                                           "journal_entry": output["journal_entry"]}, 1, settings)
    if errors:
        raise ResultValidationError("pregunta corregida inválida", errors)
    payload = payloads[0]
    verdict = check_duplicate(session, payload["statement"], job.course_id, settings, embedder, question.id)
    question.payload = payload
    if verdict.action == "drop":
        question.status = "retired"
        session.add(Verification(target_kind="question", target_id=question.id, verdict="bad", category="duplicate",
                                 dup_of=verdict.related_question_id, reviewer="core:exact", run_id=run.id, job_id=job.id))
        return {"retired": question.id}
    candidates = [{"question_id": question.id, **candidate} for candidate in verdict.candidates or []]
    verify = enqueue_verification(session, job, chunk, [question], candidates, job.payload["round"] + 1, settings)
    return {"verify_job_id": verify.id}


def process_flag_fix(session, job, output, settings, embedder, run, chunk, question):
    from types import SimpleNamespace
    from .results import ResultValidationError
    if question is None or question.status != "flagged" or question.chunk_id != chunk.id:
        return {"ignored": job.payload["question"]["id"]}
    if output["result"] == "unfixable":
        if output["question"] is not None:
            raise ResultValidationError("unfixable requiere question nula")
        question.status = "retired"
        return {"retired": question.id}
    if output["question"] is None:
        raise ResultValidationError("fixed requiere question")
    payloads, errors = validate_questions({"questions": [output["question"]], "skipped_reason": None,
                                           "journal_entry": output["journal_entry"]}, 1, settings)
    if errors:
        raise ResultValidationError("pregunta corregida inválida", errors)
    payload = payloads[0]
    verdict = check_duplicate(session, payload["statement"], question.course_id, settings, embedder, question.id)
    if verdict.action == "drop":
        question.status = "retired"
        session.add(Verification(target_kind="question", target_id=question.id, verdict="bad", category="duplicate",
                                 dup_of=verdict.related_question_id, reviewer="core:exact", run_id=run.id, job_id=job.id))
        return {"retired": question.id}
    candidates = [{"question_id": question.id, **c} for c in verdict.candidates or []]
    candidate = SimpleNamespace(id=question.id, payload=payload)
    verify = enqueue_verification(session, job, chunk, [candidate], candidates, job.payload["round"] + 1, settings)
    verify.payload = {**verify.payload, "flag_fix": True, "flag_fixed_payload": payload, "fix_run_id": run.id}
    return {"verify_job_id": verify.id}


def process_flag_fix_verification(session, job, output, settings, embedder, run, chunk):
    from .flag_review import activate
    from .questions import create_reviewable_question
    question = session.get(Question, job.payload["questions"][0]["id"])
    if question is None or question.status != "flagged" or question.chunk_id != chunk.id:
        return {"ignored": job.payload["questions"][0]["id"]}
    item = output["items"][0]
    session.add(Verification(target_kind="question", target_id=question.id, verdict=item["v"],
                             category=item["c"], dup_of=item["dup_of"], reviewer=f"{run.backend}:{run.model}",
                             run_id=run.id, job_id=job.id))
    if item["v"] != "ok":
        question.status = "retired"
        return {"retired": [question.id]}
    payload = job.payload["flag_fixed_payload"]
    if payload["answer"] != question.payload["answer"]:
        question.status = "retired"
        replacement = create_reviewable_question(session, course_id=question.course_id, chunk_id=question.chunk_id,
                    source_document_id=question.source_document_id, type=question.type, origin=question.origin,
                    run_id=job.payload["fix_run_id"], replaces_id=question.id, payload=payload, status="pending_verification")
        activate(session, replacement, chunk, settings, embedder)
        return {"activated": [replacement.id], "retired": [question.id]}
    changed_statement = payload["statement"] != question.payload["statement"]
    question.payload = payload
    question.payload_version += 1
    activate(session, question, chunk, settings, embedder, refresh=changed_statement)
    return {"activated": [question.id], "retired": []}
