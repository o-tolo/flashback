"""Pipeline de recepción de resultados del worker (decisiones 7, 11, 12).

generate_chunk → validación → dedup por bandas → alta + proyección a disco
                 → muestreo judge_qa (contexto limpio: pregunta + fragmento)
judge_qa / judge_dedup → decisión registrada y reversible; veredicto negativo
                 suspende la pregunta conservando su historial.
summarize_document / update_scratchpad → M7, se aceptan sin procesar.
"""

import random

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import DocumentChunk, Job, JudgeDecision, Question, utcnow
from .dedup import check_duplicate, insert_question_vector
from .embeddings import EmbeddingClient
from .projection import project_document_questions


class ResultValidationError(ValueError):
    pass


def _validate_mcq(item: dict, settings: Settings) -> dict:
    statement = item.get("statement")
    answer = item.get("answer")
    distractors = item.get("distractors")
    if not isinstance(statement, str) or not statement.strip():
        raise ResultValidationError("statement ausente o vacío")
    if not isinstance(answer, str) or not answer.strip():
        raise ResultValidationError("answer ausente o vacía")
    if not isinstance(distractors, list) or not all(
        isinstance(d, str) and d.strip() for d in distractors
    ):
        raise ResultValidationError("distractors debe ser lista de cadenas no vacías")
    return {
        "statement": statement.strip(),
        "answer": answer.strip(),
        "distractors": [d.strip() for d in distractors][: settings.distractors_stored],
        "explanation": str(item.get("explanation") or "").strip(),
    }


def process_generate_chunk(
    session: Session, job: Job, result: dict, settings: Settings, embedder: EmbeddingClient
) -> dict:
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None:
        raise ResultValidationError("chunk origen ya no existe")
    raw_questions = result.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ResultValidationError("result.questions debe ser lista no vacía")

    created, dropped, judged = [], [], []
    for item in raw_questions:
        payload = _validate_mcq(item, settings)
        verdict = check_duplicate(
            session, payload["statement"], job.course_id, settings, embedder
        )
        if verdict.action == "drop":
            question = Question(
                course_id=job.course_id, chunk_id=chunk.id, payload=payload,
                status="suspended",
            )
            session.add(question)
            session.flush()
            session.add(JudgeDecision(
                kind="dedup", question_id=question.id,
                related_question_id=verdict.related_question_id,
                verdict="dropped",
                reasoning=f"similitud coseno {verdict.similarity:.3f} > "
                          f"{settings.dedup_drop_threshold} (descarte automático)",
                job_id=None,
            ))
            dropped.append(question.id)
            continue

        question = Question(
            course_id=job.course_id, chunk_id=chunk.id, payload=payload, status="active"
        )
        session.add(question)
        session.flush()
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


def process_judge_qa(session: Session, job: Job, result: dict) -> dict:
    verdict = result.get("verdict")
    if verdict not in ("valid", "invalid"):
        raise ResultValidationError("verdict debe ser valid|invalid")
    question = session.get(Question, job.payload["question_id"])
    if question is None:
        raise ResultValidationError("pregunta juzgada ya no existe")
    session.add(JudgeDecision(
        kind="qa", question_id=question.id, verdict=verdict,
        reasoning=str(result.get("reasoning") or ""), job_id=job.id,
    ))
    if verdict == "invalid":
        question.status = "suspended"
    return {"question_id": question.id, "verdict": verdict}


def process_judge_dedup(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    verdict = result.get("verdict")
    if verdict not in ("duplicate", "distinct"):
        raise ResultValidationError("verdict debe ser duplicate|distinct")
    question = session.get(Question, job.payload["question_id"])
    if question is None:
        raise ResultValidationError("pregunta juzgada ya no existe")
    session.add(JudgeDecision(
        kind="dedup", question_id=question.id,
        related_question_id=job.payload.get("related_question_id"),
        verdict=verdict, reasoning=str(result.get("reasoning") or ""), job_id=job.id,
    ))
    if verdict == "duplicate":
        question.status = "suspended"
    elif question.chunk_id is not None:
        chunk = session.get(DocumentChunk, question.chunk_id)
        if chunk is not None:
            project_document_questions(session, chunk.document, settings)
    return {"question_id": question.id, "verdict": verdict}


def process_result(
    session: Session, job: Job, result: dict, settings: Settings, embedder: EmbeddingClient
) -> dict:
    if job.type == "generate_chunk":
        return process_generate_chunk(session, job, result, settings, embedder)
    if job.type == "judge_qa":
        return process_judge_qa(session, job, result)
    if job.type == "judge_dedup":
        return process_judge_dedup(session, job, result, settings)
    if job.type in ("summarize_document", "update_scratchpad"):
        return {"deferred": "M7"}  # decisión 19: se implementan en el hito M7
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
