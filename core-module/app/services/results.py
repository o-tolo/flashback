"""Pipeline de recepción de resultados del worker (decisiones 7, 11, 12).

generate_chunk → validación → dedup por bandas → alta + proyección a disco
                 → muestreo judge_qa (contexto limpio: pregunta + fragmento)
judge_qa / judge_dedup → decisión registrada y reversible; veredicto negativo
                 suspende la pregunta conservando su historial.
summarize_document / update_scratchpad → Markdown confirmado y proyección reparable.
"""

import random

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import DocumentChunk, Job, Question, utcnow
from .dedup import check_duplicate, insert_question_vector
from .embeddings import EmbeddingClient
from .mcq import MCQValidationError, validate_mcq
from .judges import record_judge_decision
from .projection import project_document_questions
from .questions import create_reviewable_question, question_document


class ResultValidationError(ValueError):
    pass


class ResultConflictError(ResultValidationError):
    pass


def _validate_mcq(item: dict, settings: Settings) -> dict:
    try:
        return validate_mcq(item, settings)
    except MCQValidationError as exc:
        raise ResultValidationError(str(exc)) from exc


def process_generate_chunk(
    session: Session, job: Job, result: dict, settings: Settings, embedder: EmbeddingClient
) -> dict:
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    if job.invalidated_at is not None or any(
        key in job.payload and job.payload[key] != value
        for key, value in {"content": chunk.content, "heading_path": chunk.heading_path,
                           "language": chunk.document.language}.items()
    ):
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    raw_questions = result.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ResultValidationError("result.questions debe ser lista no vacía")

    payloads = [_validate_mcq(item, settings) for item in raw_questions]
    from .pending_embeddings import retry_questions
    retry_questions(session, settings, embedder, settings.embedding_retry_batch)
    created, dropped, judged = [], [], []
    for payload in payloads:
        verdict = check_duplicate(
            session, payload["statement"], job.course_id, settings, embedder
        )
        if verdict.action == "drop":
            question = Question(
                course_id=job.course_id, chunk_id=chunk.id, payload=payload,
                source_document_id=chunk.document_id, status="suspended",
            )
            session.add(question)
            session.flush()
            record_judge_decision(
                session, question, kind="dedup",
                related_question_id=verdict.related_question_id,
                verdict="dropped",
                reasoning=f"similitud coseno {verdict.similarity:.3f} > "
                          f"{settings.dedup_drop_threshold} (descarte automático)",
                job_id=job.id,
            )
            dropped.append(question.id)
            continue

        question = create_reviewable_question(
            session, course_id=job.course_id, chunk_id=chunk.id,
            source_document_id=chunk.document_id, payload=payload, status="active"
        )
        if verdict.embedding is not None:
            insert_question_vector(session, question.id, verdict.embedding)
            question.embedded_at = utcnow()
        created.append(question.id)

        if verdict.action == "judge":
            related = session.get(Question, verdict.related_question_id)
            session.add(Job(
                type="judge_dedup", course_id=job.course_id, chunk_id=chunk.id,
                payload={
                    "question_id": question.id,
                    "related_question_id": related.id,
                    "statement": payload["statement"],
                    "related_statement": related.payload["statement"],
                    "similarity": verdict.similarity,
                },
                priority=settings.priority_judge,
            ))
            judged.append(question.id)

    for question_id in created:
        if random.random() < settings.judge_qa_sampling:
            question = session.get(Question, question_id)
            session.add(Job(
                type="judge_qa", course_id=job.course_id, chunk_id=chunk.id,
                payload={
                    "question_id": question.id,
                    "statement": question.payload["statement"],
                    "answer": question.payload["answer"],
                    "source": chunk.content,
                },
                priority=settings.priority_judge,
            ))

    project_document_questions(session, chunk.document, settings)
    return {"created": created, "dropped": dropped, "judged_dedup": judged}


def process_judge_qa(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    verdict = result.get("verdict")
    if verdict not in ("valid", "invalid"):
        raise ResultValidationError("verdict debe ser valid|invalid")
    question = session.get(Question, job.payload["question_id"])
    if question is None:
        raise ResultValidationError("pregunta juzgada ya no existe")
    previous_status = question.status
    record_judge_decision(
        session, question, kind="qa", verdict=verdict,
        reasoning=str(result.get("reasoning") or ""), job_id=job.id,
    )
    if question.status != previous_status:
        document = question_document(session, question)
        if document is not None:
            project_document_questions(session, document, settings)
    return {"question_id": question.id, "verdict": verdict}


def process_judge_dedup(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    verdict = result.get("verdict")
    if verdict not in ("duplicate", "distinct"):
        raise ResultValidationError("verdict debe ser duplicate|distinct")
    question = session.get(Question, job.payload["question_id"])
    if question is None:
        raise ResultValidationError("pregunta juzgada ya no existe")
    related_id = job.payload.get("related_question_id")
    if related_id is not None and session.get(Question, related_id) is None:
        raise ResultValidationError("pregunta relacionada ya no existe")
    previous_status = question.status
    record_judge_decision(
        session, question, kind="dedup",
        related_question_id=job.payload.get("related_question_id"),
        verdict=verdict, reasoning=str(result.get("reasoning") or ""), job_id=job.id,
    )
    if question.status != previous_status:
        document = question_document(session, question)
        if document is not None:
            project_document_questions(session, document, settings)
    return {"question_id": question.id, "verdict": verdict}


def process_result(
    session: Session, job: Job, result: dict, settings: Settings, embedder: EmbeddingClient
) -> dict:
    if job.type == "generate_chunk":
        return process_generate_chunk(session, job, result, settings, embedder)
    if job.type == "judge_qa":
        return process_judge_qa(session, job, result, settings)
    if job.type == "judge_dedup":
        return process_judge_dedup(session, job, result, settings)
    if job.type in ("summarize_document", "update_scratchpad"):
        from .artifacts import ArtifactConflictError, store_artifact
        try:
            return store_artifact(session, job, result, settings)
        except ArtifactConflictError as exc:
            raise ResultConflictError(str(exc)) from exc
        except ValueError as exc:
            raise ResultValidationError(str(exc)) from exc
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
