"""Recepción de resultados del Worker (C1): validación → efectos en la base.

Toda salida pasa por validación propia (esquema + reglas) antes de tocar la
base, tanto si el Worker validó como si no (regla de contrato 4). La entrada
de diario (`journal_entry`) se guarda en la misma transacción que el resultado.
"""

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import DocumentChunk, GenerationRun, Job, Question, utcnow
from .dedup import check_duplicate, insert_question_vector
from .embeddings import EmbeddingClient
from .judges import record_judge_decision
from .mcq import MCQValidationError, validate_mcq
from .projection import project_document_questions
from .questions import create_reviewable_question
from .schemas import output_schema, schema_errors


class ResultValidationError(ValueError):
    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or [message]


class ResultConflictError(ResultValidationError):
    pass


def validate_output(job: Job, output: object, settings: Settings) -> list[str]:
    """Errores de esquema (incluye journal_entry obligatorio); lista vacía si es válida."""
    if not isinstance(output, dict):
        return ["$: la salida debe ser un objeto"]
    return schema_errors(output_schema(job.type, job.payload, settings), output)


def _validate_mcq(item: dict, settings: Settings) -> dict:
    try:
        payload = validate_mcq(item, settings)
    except MCQValidationError as exc:
        raise ResultValidationError(str(exc)) from exc
    if not payload["explanation"]:
        raise ResultValidationError("explanation es obligatoria en las preguntas generadas")
    return payload


def process_generate_questions(session: Session, job: Job, output: dict, settings: Settings,
                               embedder: EmbeddingClient, run: GenerationRun) -> dict:
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    if job.invalidated_at is not None or any(
        key in job.payload and job.payload[key] != value
        for key, value in {"content": chunk.content, "heading_path": chunk.heading_path,
                           "language": chunk.document.language}.items()
    ):
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    raw_questions = output["questions"]
    if not raw_questions and not (output.get("skipped_reason") or "").strip():
        raise ResultValidationError("sin preguntas: indica skipped_reason")

    payloads = [_validate_mcq(item, settings) for item in raw_questions]
    from .pending_embeddings import retry_questions
    retry_questions(session, settings, embedder, settings.embedding_retry_batch)
    created, dropped = [], []
    for payload in payloads:
        verdict = check_duplicate(session, payload["statement"], job.course_id, settings, embedder)
        if verdict.action == "drop":
            question = Question(
                course_id=job.course_id, chunk_id=chunk.id, payload=payload, run_id=run.id,
                source_document_id=chunk.document_id, status="suspended",
            )
            session.add(question)
            session.flush()
            record_judge_decision(
                session, question, kind="dedup", related_question_id=verdict.related_question_id,
                verdict="dropped", reasoning="pregunta idéntica tras normalizar (descarte directo)",
                job_id=job.id,
            )
            dropped.append(question.id)
            continue
        question = create_reviewable_question(
            session, course_id=job.course_id, chunk_id=chunk.id, run_id=run.id,
            source_document_id=chunk.document_id, payload=payload, status="active",
        )
        if verdict.embedding is not None:
            insert_question_vector(session, question.id, verdict.embedding)
            question.embedded_at = utcnow()
        created.append(question.id)
    project_document_questions(session, chunk.document, settings)
    return {"created": created, "dropped": dropped, "skipped_reason": output.get("skipped_reason")}


def process_journal_compact(session: Session, job: Job, output: dict, settings: Settings) -> dict:
    from .journal import apply_compaction
    return apply_compaction(session, job, output)


def process_result(session: Session, job: Job, output: dict, settings: Settings,
                   embedder: EmbeddingClient, run: GenerationRun) -> dict:
    if job.type == "generate_questions":
        return process_generate_questions(session, job, output, settings, embedder, run)
    if job.type == "journal_compact":
        return process_journal_compact(session, job, output, settings)
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
