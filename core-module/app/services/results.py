## @file results.py
# @brief Valida y aplica resultados del worker dentro de la transacción del llamador.
# @details Despacha generación de preguntas, juicios QA/dedup y artefactos Markdown.
# Programa las proyecciones para después del commit.
# @note El llamador protege la operación y confirma los efectos junto con el job,
# o revierte los cambios si falla.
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


## @brief Indica que el resultado no cumple el contrato necesario para aplicarlo.
# @details Agrupa errores de preguntas, fuentes, veredictos, tipos de trabajo
# y contenido de artefactos como subclase de ValueError.
class ResultValidationError(ValueError):
    pass


## @brief Distingue un conflicto de versiones al recibir un artefacto Markdown.
# @details process_result la emite al traducir ArtifactConflictError con su texto y causa.
# @note Debe capturarse antes que su clase base ResultValidationError.
class ResultConflictError(ResultValidationError):
    pass


## @brief Valida una pregunta MCQ y traduce MCQValidationError a ResultValidationError.
# @details validate_mcq comprueba statement/answer no vacíos y distractores suficientes,
# no vacíos y distintos entre sí y de answer tras normalizarlos. Comprueba todos
# antes de truncar la lista y exige explanation textual cuando aparece.
# @param item Pregunta recibida del worker cuya estructura se valida.
# @param settings Límites con 1 <= distractors_shown <= distractors_stored.
# @return Nuevo diccionario con statement, answer, distractors hasta distractors_stored
# y explanation (vacía si falta), sin espacios en los extremos ni campos ajenos.
# @exception ResultValidationError Si validate_mcq lanza MCQValidationError;
# conserva el mensaje y encadena la excepción como causa.
def _validate_mcq(item: dict, settings: Settings) -> dict:
    try:
        return validate_mcq(item, settings)
    except MCQValidationError as exc:
        raise ResultValidationError(str(exc)) from exc


## @brief Inserta preguntas MCQ, deduplica y programa juicios y proyección.
# @details Reintenta hasta embedding_retry_batch preguntas activas pendientes,
# incluso de otros cursos, antes del lote nuevo. Compara con MCQ activas válidas
# del curso: similitud > dedup_drop_threshold descarta; en caso contrario,
# similitud >= dedup_judge_threshold pide arbitraje; el resto se acepta.
# @param session Sesión que reúne preguntas, estados, vectores, decisiones y jobs.
# @param job Trabajo generate_chunk con curso, chunk y snapshot de origen en payload.
# @param result Diccionario con questions como lista no vacía de preguntas MCQ.
# @param settings Límites MCQ, umbrales dedup, reintentos, muestreo QA, prioridad y rutas.
# @param embedder Cliente de embeddings para los reintentos y las preguntas nuevas.
# @return Diccionario de listas de UUID: created para altas activas, dropped para
# descartes suspendidos y judged_dedup para altas enviadas al juez, incluidas en created.
# @exception ResultValidationError Si falta el chunk, está retirado o su documento
# está borrado, el job está invalidado, difiere el snapshot presente o el lote es inválido.
# @exception SQLAlchemyError Si fallan consultas, flush o escrituras, incluido el índice vectorial.
# @exception UnsafePathError Si una proyección del lote o de los reintentos tiene una ruta insegura.
# @note El llamador revierte la operación si falla tras validar el lote; los reintentos
# pueden suspender preguntas existentes conservando su progreso.
def process_generate_chunk(
    session: Session, job: Job, result: dict, settings: Settings, embedder: EmbeddingClient
) -> dict:
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    # Comprobamos solo los campos content, heading_path y language presentes en el snapshot.
    if job.invalidated_at is not None or any(
        key in job.payload and job.payload[key] != value
        for key, value in {"content": chunk.content, "heading_path": chunk.heading_path,
                           "language": chunk.document.language}.items()
    ):
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    raw_questions = result.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        raise ResultValidationError("result.questions debe ser lista no vacía")

    # Validamos todo el lote antes de reintentar embeddings o insertar preguntas.
    payloads = [_validate_mcq(item, settings) for item in raw_questions]
    from .pending_embeddings import retry_questions
    retry_questions(session, settings, embedder, settings.embedding_retry_batch)
    created, dropped, judged = [], [], []
    for payload in payloads:
        verdict = check_duplicate(
            session, payload["statement"], job.course_id, settings, embedder
        )
        if verdict.action == "drop":
            # Conservamos el descarte y su decisión, sin estado de repaso ni vector.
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

        # Creamos la pregunta activa con su QuestionState inicial.
        question = create_reviewable_question(
            session, course_id=job.course_id, chunk_id=chunk.id,
            source_document_id=chunk.document_id, payload=payload, status="active"
        )
        # Si falta el embedding, dejamos embedded_at pendiente para deduplicar después.
        if verdict.embedding is not None:
            insert_question_vector(session, question.id, verdict.embedding)
            question.embedded_at = utcnow()
        created.append(question.id)

        if verdict.action == "judge":
            # Encolamos el arbitraje con ambos enunciados y la similitud calculada.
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

    # Muestreamos cada alta con judge_qa_sampling, incluso si ya requiere arbitraje dedup.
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

    # Programamos la proyección del documento para después del commit.
    project_document_questions(session, chunk.document, settings)
    return {"created": created, "dropped": dropped, "judged_dedup": judged}


## @brief Registra un veredicto QA y programa la proyección si cambia el estado.
# @details invalid suspende la pregunta con source_suspended=False; valid registra
# la decisión sin reactivar una suspensión. Conserva QuestionState e historial.
# @param session Sesión que conserva la decisión y el cambio de estado.
# @param job Trabajo judge_qa con question_id en payload; su id vincula la decisión.
# @param result Diccionario con verdict="valid"/"invalid" y reasoning opcional;
# reasoning se convierte a texto, o a cadena vacía si falta o es falso.
# @param settings Configuración de rutas para la proyección.
# @return Diccionario {"question_id": str, "verdict": str} con el UUID y el veredicto recibido.
# @exception ResultValidationError Si el veredicto no es válido o falta la pregunta.
# @exception KeyError Si falta question_id en job.payload.
# @exception SQLAlchemyError Si fallan consultas, autoflush o persistencia delegada.
# @exception UnsafePathError Si el documento tiene una ruta de proyección insegura.
# @note La decisión conserva estado previo y huellas para revertir la suspensión,
# también tras juicios negativos repetidos. El llamador confirma o revierte los cambios.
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
    # Si cambia el estado, buscamos el documento para programar su proyección.
    if question.status != previous_status:
        document = question_document(session, question)
        if document is not None:
            project_document_questions(session, document, settings)
    return {"question_id": question.id, "verdict": verdict}


## @brief Registra el arbitraje dedup y programa la proyección si cambia el estado.
# @details duplicate suspende la pregunta juzgada con source_suspended=False;
# distinct registra la decisión sin reactivarla. Conserva la pregunta relacionada,
# QuestionState y el historial de repaso.
# @param session Sesión que conserva la decisión y la posible suspensión.
# @param job Trabajo judge_dedup con question_id y related_question_id opcional en payload.
# @param result Diccionario con verdict="duplicate"/"distinct" y reasoning opcional;
# reasoning se convierte a texto, o a cadena vacía si falta o es falso.
# @param settings Configuración de rutas para la proyección.
# @return Diccionario {"question_id": str, "verdict": str} con el UUID y el veredicto recibido.
# @exception ResultValidationError Si el veredicto no es válido, falta la pregunta
# juzgada o no existe la relacionada cuyo identificador se proporcionó.
# @exception KeyError Si falta question_id en job.payload.
# @exception SQLAlchemyError Si fallan consultas, autoflush o persistencia delegada.
# @exception UnsafePathError Si el documento tiene una ruta de proyección insegura.
# @note La decisión conserva relación, estado previo y huellas para revertirla,
# también tras juicios negativos repetidos. El llamador confirma o revierte los cambios.
def process_judge_dedup(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    verdict = result.get("verdict")
    if verdict not in ("duplicate", "distinct"):
        raise ResultValidationError("verdict debe ser duplicate|distinct")
    question = session.get(Question, job.payload["question_id"])
    if question is None:
        raise ResultValidationError("pregunta juzgada ya no existe")
    # Admitimos jobs heredados sin related_question_id; si se proporciona, debe existir.
    related_id = job.payload.get("related_question_id")
    if related_id is not None and session.get(Question, related_id) is None:
        raise ResultValidationError("pregunta relacionada ya no existe")
    previous_status = question.status
    record_judge_decision(
        session, question, kind="dedup",
        related_question_id=job.payload.get("related_question_id"),
        verdict=verdict, reasoning=str(result.get("reasoning") or ""), job_id=job.id,
    )
    # Si cambia el estado, buscamos el documento para programar su proyección.
    if question.status != previous_status:
        document = question_document(session, question)
        if document is not None:
            project_document_questions(session, document, settings)
    return {"question_id": question.id, "verdict": verdict}


## @brief Aplica el resultado mediante el procesador del tipo de trabajo.
# @details Delega generate_chunk, judge_qa y judge_dedup en sus procesadores;
# summarize_document y update_scratchpad guardan Markdown con store_artifact.
# @param session Sesión del llamador que recibe los cambios y las intenciones de proyección.
# @param job Trabajo persistido con type y payload adecuados para su procesador.
# @param result Diccionario del worker con questions, verdict o markdown/text según el tipo.
# @param settings Configuración de validación, generación y proyección.
# @param embedder Cliente de embeddings utilizado por generate_chunk.
# @return Diccionario del procesador: listas de UUID created/dropped/judged_dedup,
# question_id/verdict para juicios, o artifact_id entero y relative_path para artefactos.
# @exception ResultConflictError Si store_artifact detecta un conflicto de versiones;
# conserva ArtifactConflictError como causa.
# @exception ResultValidationError Por tipo desconocido, validación del procesador
# o ValueError de store_artifact; los conflictos usan la subclase ResultConflictError.
# @exception SQLAlchemyError Si fallan consultas o escrituras de cualquier rama.
# @exception KeyError Si un juicio carece de question_id en job.payload.
# @exception UnsafePathError Si una proyección de preguntas tiene una ruta insegura.
# @note El llamador bloquea, comprueba el estado del job y confirma o revierte la
# operación. Las marcas dirty permiten reparar la publicación después del commit.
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
            # Traducimos el conflicto antes que los demás ValueError y conservamos la causa.
            raise ResultConflictError(str(exc)) from exc
        except ValueError as exc:
            raise ResultValidationError(str(exc)) from exc
    raise ResultValidationError(f"tipo de trabajo desconocido: {job.type}")
