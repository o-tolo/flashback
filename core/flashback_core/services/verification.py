"""Encadena verificación, corrección y publicación de preguntas."""

from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DocumentChunk, Job, Question, Verification, utcnow
from .dedup import check_duplicate, insert_question_vector
from .projection import project_document_questions
from .validation import validate_questions

_ACTIVE_JOBS = ["pending", "claimed"]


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


def in_flight_question_ids(session, exclude_job_id: int | None = None) -> set[str]:
    """Preguntas que ya viajan en una verificación o en una corrección pendiente o en curso."""
    found: set[str] = set()
    for job in session.scalars(select(Job).where(Job.type.in_(("verify_questions", "fix_question")),
                                                 Job.status.in_(_ACTIVE_JOBS), Job.invalidated_at.is_(None),
                                                 Job.id != (exclude_job_id or 0))):
        found.update(q["id"] for q in job.payload.get("questions", []))
    return found


def question_round(session, question) -> int:
    """Ronda de verificación que le toca a una pregunta: cada veredicto `bad` anterior costó una corrección."""
    return session.scalar(select(func.count()).select_from(Verification).where(
        Verification.target_kind == "question", Verification.target_id == question.id, Verification.verdict == "bad")) or 0


def enqueue_waiting(session, parent, chunk, questions, settings, candidates=None) -> list[Job]:
    """Encola una verificación por ronda con las preguntas dadas (normalmente una sola: todas comparten ronda)."""
    by_round: dict[int, list] = {}
    for question in questions:
        by_round.setdefault(question_round(session, question), []).append(question)
    jobs = []
    for round_number, group in sorted(by_round.items()):
        ids = {q.id for q in group}
        job = enqueue_verification(session, parent, chunk, group,
                                   [c for c in candidates or [] if c["question_id"] in ids], round_number, settings)
        if job is not None:
            jobs.append(job)
    return jobs


def waiting_questions(session) -> list[Question]:
    """Preguntas `pending_verification` que nadie va a verificar: ni viajan en un trabajo ni hay generación o corrección pendiente
    en su fragmento (esos trabajos verificarán al terminar). Es la señal de una pregunta atascada."""
    session.flush()
    busy = in_flight_question_ids(session)
    producing = {j.chunk_id for j in session.scalars(select(Job).where(
        Job.type.in_(("node_question", "fix_question")), Job.status.in_(_ACTIVE_JOBS), Job.invalidated_at.is_(None)))}
    return [question for question in session.scalars(select(Question).where(
        Question.status == "pending_verification", Question.chunk_id.is_not(None)).order_by(Question.created_at, Question.id))
        if question.id not in busy and question.chunk_id not in producing]


def flush_waiting_questions(session, settings) -> list[int]:
    """Red de seguridad (`graph advance`, fallo de un trabajo): verifica las preguntas que `waiting_questions` encuentra atascadas.

    Una pregunta queda así si el trabajo que debía enviarla a verificación nunca llegó a hacerlo (el último de un lote falló,
    o terminó sin tener preguntas propias por verificar).
    """
    by_chunk: dict[int, list[Question]] = {}
    for question in waiting_questions(session):
        by_chunk.setdefault(question.chunk_id, []).append(question)
    jobs = []
    for chunk_id, questions in by_chunk.items():
        chunk = session.get(DocumentChunk, chunk_id)
        if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
            continue
        parent = SimpleNamespace(id=None, course_id=questions[0].course_id)
        jobs.extend(job.id for job in enqueue_waiting(session, parent, chunk, questions, settings))
    return jobs


def retire_failed_fix(session, job) -> None:
    """Una corrección agotó sus intentos: sus preguntas no se pueden arreglar y se retiran (como `unfixable`)."""
    if job.payload.get("origin") == "flag":
        return
    for item in job.payload.get("questions", []):
        question = session.get(Question, item["id"])
        if question is not None and question.status == "pending_verification":
            question.status = "retired"


def flush_fixed_questions(session, job, chunk, settings, embedder, known=None):
    """Re-verifica juntas las preguntas corregidas por los trabajos hermanos de una misma verificación.

    Cada corrección va en su propio trabajo, pero verificarlas de una en una repetiría la sobrecarga fija de cada llamada.
    La última corrección que termina encola un único `verify_questions` con todas las que siguen esperando.
    """
    siblings = list(session.scalars(select(Job).where(Job.type == "fix_question", Job.invalidated_at.is_(None),
                                                      Job.parent_job_id == job.parent_job_id))) if job.parent_job_id else [job]
    if any(s.id != job.id and s.status in _ACTIVE_JOBS for s in siblings):
        return None
    busy = in_flight_question_ids(session, exclude_job_id=job.id)
    waiting, candidates = [], []
    for sibling in siblings:
        for item in sibling.payload["questions"]:
            question = session.get(Question, item["id"])
            if (question is None or question.status != "pending_verification" or question.chunk_id != chunk.id
                    or question.id in busy or any(q.id == question.id for q in waiting)):
                continue
            waiting.append(question)
            found = (known or {}).get(question.id)
            if found is None:
                verdict = check_duplicate(session, question.payload["statement"], job.course_id, settings, embedder, question.id)
                found = [{"question_id": question.id, **c} for c in verdict.candidates or []]
            candidates.extend(found)
    jobs = enqueue_waiting(session, job, chunk, waiting, settings, candidates)
    return jobs[0] if jobs else None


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
    activated, retired, fixes, to_fix = [], [], [], []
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
            to_fix.append({**question_input(question), "category": item["c"]})
    for start in range(0, len(to_fix), settings.verify_fix_batch):
        fix = Job(type="fix_question", profile="generate", course_id=job.course_id, chunk_id=chunk.id,
                  parent_job_id=job.id, priority=settings.priority_judge,
                  payload={"fragment": fragment(chunk), "questions": to_fix[start:start + settings.verify_fix_batch],
                           "verifier_note": output["journal_entry"], "round": round_number})
        session.add(fix)
        session.flush()
        fixes.append(fix.id)
    if activated:
        project_document_questions(session, chunk.document, settings)
    return {"activated": activated, "retired": retired, "fix_jobs": fixes}


def _fixed_payload(item, job, settings):
    """Pregunta corregida ya validada (el esquema y `validate_output` la comprobaron antes): su carga normalizada."""
    from .results import ResultValidationError
    payloads, errors = validate_questions({"questions": [item["question"]], "skipped_reason": None,
                                           "journal_entry": "-"}, 1, settings)
    if errors:
        raise ResultValidationError("pregunta corregida inválida", errors)
    return payloads[0]


def process_fix(session, job, output, settings, embedder, run):
    """Aplica las correcciones de un lote: cada pregunta se retira, se descarta por duplicada o queda esperando su re-verificación."""
    from .results import ResultConflictError
    chunk = ensure_current(session, job)
    if job.payload.get("origin") == "flag":
        return process_flag_fix(session, job, output, settings, embedder, run, chunk)
    retired, known, skipped = [], {}, []
    for item in output["items"]:
        question = session.get(Question, item["id"])
        if question is None or question.status != "pending_verification" or question.chunk_id != chunk.id:
            skipped.append(item["id"])  # ya no espera esta corrección: el resto del lote sigue valiendo
            continue
        if item["result"] == "unfixable":
            question.status = "retired"
            retired.append(question.id)
            continue
        payload = _fixed_payload(item, job, settings)
        verdict = check_duplicate(session, payload["statement"], job.course_id, settings, embedder, question.id)
        question.payload = payload
        if verdict.action == "drop":
            question.status = "retired"
            session.add(Verification(target_kind="question", target_id=question.id, verdict="bad", category="duplicate",
                                     dup_of=verdict.related_question_id, reviewer="core:exact", run_id=run.id, job_id=job.id))
            retired.append(question.id)
        else:
            known[question.id] = [{"question_id": question.id, **c} for c in verdict.candidates or []]
    if len(skipped) == len(output["items"]):
        raise ResultConflictError("las preguntas ya no esperan esta corrección")
    session.flush()
    verify = flush_fixed_questions(session, job, chunk, settings, embedder, known)
    return {"retired": retired, "skipped": skipped, "verify_job_id": verify.id if verify else None}


def process_flag_fix(session, job, output, settings, embedder, run, chunk):
    """Corrección de una marca del usuario: siempre una sola pregunta, y se verifica sola antes de reactivarla."""
    from types import SimpleNamespace
    item = output["items"][0]
    question = session.get(Question, item["id"])
    if question is None or question.status != "flagged" or question.chunk_id != chunk.id:
        return {"ignored": item["id"]}
    if item["result"] == "unfixable":
        question.status = "retired"
        return {"retired": question.id}
    payload = _fixed_payload(item, job, settings)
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
