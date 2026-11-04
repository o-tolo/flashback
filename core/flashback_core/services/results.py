"""Valida los resultados del Worker y aplica sus efectos transaccionales."""

from ..models import DocumentChunk, Question, Verification
from .dedup import check_duplicate
from .questions import create_reviewable_question
from .schemas import output_schema, schema_errors
from .validation import validate_questions


class ResultValidationError(ValueError):
    def __init__(self, message, errors=None):
        super().__init__(message)
        self.errors = errors or [message]


class ResultConflictError(ResultValidationError):
    pass


def validate_output(job, output, settings):
    if not isinstance(output, dict):
        return ["$: la salida debe ser un objeto"]
    errors = schema_errors(output_schema(job.type, job.payload, settings), output)
    if not errors and not output["journal_entry"].strip():
        errors.append("V1: journal_entry no puede estar vacío")
    if not errors and job.type == "generate_questions":
        _, errors = validate_questions(output, int(job.payload.get("target_count") or 1), settings)
    if not errors and job.type == "fix_question" and output["result"] == "fixed" and output["question"] is not None:
        _, errors = validate_questions({"questions": [output["question"]], "skipped_reason": None,
                                        "journal_entry": output["journal_entry"]}, 1, settings)
    return errors


def process_generate_questions(session, job, output, settings, embedder, run):
    from .verification import enqueue_verification
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    if job.invalidated_at is not None or any(
        key in job.payload and job.payload[key] != value
        for key, value in {"content": chunk.content, "heading_path": chunk.heading_path,
                           "language": chunk.document.language}.items()
    ):
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    payloads, errors = validate_questions(output, int(job.payload.get("target_count") or 1), settings)
    if errors:
        raise ResultValidationError("preguntas inválidas", errors)
    from .pending_embeddings import retry_questions
    retry_questions(session, settings, embedder, settings.embedding_retry_batch)
    created, dropped, pending, candidates = [], [], [], []
    for payload in payloads:
        verdict = check_duplicate(session, payload["statement"], job.course_id, settings, embedder)
        question = create_reviewable_question(session, course_id=job.course_id, chunk_id=chunk.id, run_id=run.id,
                     source_document_id=chunk.document_id, payload=payload,
                     status="retired" if verdict.action == "drop" else "pending_verification")
        if verdict.action == "drop":
            session.add(Verification(target_kind="question", target_id=question.id, verdict="bad", category="duplicate",
                                     dup_of=verdict.related_question_id, reviewer="core:exact", run_id=run.id, job_id=job.id))
            dropped.append(question.id)
        else:
            created.append(question.id)
            pending.append(question)
            candidates.extend({"question_id": question.id, **candidate} for candidate in verdict.candidates or [])
    verify = enqueue_verification(session, job, chunk, pending, candidates, 0, settings)
    return {"created": created, "dropped": dropped, "skipped_reason": output.get("skipped_reason"),
            "verify_job_id": verify.id if verify else None}


def process_result(session, job, output, settings, embedder, run):
    if job.type == "generate_questions":
        return process_generate_questions(session, job, output, settings, embedder, run)
    if job.type == "verify_questions":
        from .verification import process_verification
        return process_verification(session, job, output, settings, embedder, run)
    if job.type == "fix_question":
        from .verification import process_fix
        return process_fix(session, job, output, settings, embedder, run)
    if job.type == "journal_compact":
        from .journal import apply_compaction
        return apply_compaction(session, job, output)
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
