## @file results.py
# @brief Valida y aplica resultados del worker dentro de la transacción del llamador.
# @details Despacha generación de preguntas, juicios QA/dedup y artefactos Markdown.
# La generación valida todo el lote antes de insertar, deduplica y conserva las
# decisiones de suspensión; las proyecciones se programan para después del commit.
# Distingue errores de validación de conflictos de versión de artefactos mediante
# excepciones propias, manteniendo las causas al traducir los errores específicos.
# @note Las funciones no hacen commit ni rollback. La ruta receptora protege la
# operación con BEGIN IMMEDIATE, confirma sus efectos junto con la aceptación del
# job o revierte los cambios antes de registrar el fallo y responder al worker.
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
# @details Especializa ValueError para validar preguntas, fuentes vigentes,
# veredictos y tipos de trabajo. También recibe la traducción de MCQValidationError
# y de errores ValueError del almacenamiento de artefactos que no sean conflictos.
# @note Instancia de ResultValidationError con el motivo recibido en sus argumentos.
# @exception ResultValidationError La emiten los procesadores ante las condiciones
# de validación que documenta cada uno; construir la clase no valida resultados.
# @note La clase no revierte cambios. La ruta receptora revierte los efectos y
# registra el job como fallido con respuesta 422 para esta categoría de error.
class ResultValidationError(ValueError):
    pass


## @brief Distingue un conflicto de versiones al recibir un artefacto Markdown.
# @details Es subclase de ResultValidationError, pero process_result la emite
# específicamente al traducir ArtifactConflictError, preservando su texto y causa.
# Separa los snapshots obsoletos del contenido inválido sin cambiar su detección.
# @note Instancia de ResultConflictError con el motivo recibido en sus argumentos.
# @exception ResultConflictError La emite process_result si el origen o destino
# del artefacto entra en uno de los conflictos detectados por store_artifact.
# @note Debe capturarse antes que ResultValidationError. La ruta receptora revierte
# los efectos, marca el job fallido e invalidado y responde 409; la clase no lo hace.
class ResultConflictError(ResultValidationError):
    pass


## @brief Normaliza una pregunta MCQ y traduce sus errores al contrato de resultados.
# @details Delega en validate_mcq: exige objeto con statement/answer no vacíos,
# distractores textuales no vacíos y suficientes, distintos entre sí y de answer
# tras normalizarlos, explanation textual si aparece y configuración con
# 1 <= distractors_shown <= distractors_stored. Valida todos los distractores antes
# de truncarlos; elimina espacios de los extremos y omite campos ajenos al contrato.
# @param item Pregunta recibida del worker; el validador comprueba su estructura real.
# @param settings Configuración que fija distractores mostrados y almacenados.
# @return Nuevo diccionario con statement, answer, distractors limitado a
# distractors_stored y explanation, que vale cadena vacía si no se proporcionó.
# @exception ResultValidationError Si validate_mcq lanza MCQValidationError por
# estructura, textos, distractores o configuración inválidos; conserva mensaje y causa.
# @note No modifica item ni persiste datos; solo MCQValidationError se traduce,
# por lo que las excepciones ajenas a esa categoría mantienen su tipo original.
def _validate_mcq(item: dict, settings: Settings) -> dict:
    try:
        return validate_mcq(item, settings)
    except MCQValidationError as exc:
        raise ResultValidationError(str(exc)) from exc


## @brief Aplica un lote MCQ validado, deduplica y programa sus controles y proyección.
# @details Carga el chunk del job y rechaza su ausencia, retirada o documento
# borrado. Rechaza invalidated_at y compara los campos content, heading_path y
# language que estén presentes en job.payload con los valores vigentes; los campos
# de snapshot ausentes no se comparan. Exige result.questions como lista no vacía
# y construye todos los payloads normalizados antes de reintentar embeddings o
# insertar preguntas: un fallo de validación del lote no deja altas parciales aquí.
# retry_questions reintenta primero hasta embedding_retry_batch preguntas activas
# pendientes, que pueden pertenecer a otros cursos, usando la misma transacción.
# Después check_duplicate compara cada enunciado con MCQ activas válidas del curso:
# similitud mayor que dedup_drop_threshold produce drop; desde dedup_judge_threshold
# produce judge; el resto se acepta. Si el servicio no aporta embeddings, acepta
# y deja embedded_at pendiente para una deduplicación posterior.
# drop inserta una Question suspendida y una decisión dedup "dropped" auditable,
# sin crear su estado inicial de repaso ni insertar vector. accept y judge usan
# create_reviewable_question para crear pregunta activa y QuestionState juntos;
# con embedding disponible insertan el vector y fijan embedded_at. judge añade
# además un job judge_dedup con las dos preguntas, sus enunciados y la similitud.
# created, dropped y judged acumulan identificadores: judged es un subconjunto de
# created. Cada alta activa se muestrea por separado con judge_qa_sampling, incluso
# si ya necesita arbitraje dedup; el job QA lleva statement, answer y el chunk limpio
# como source. Finalmente marca/programa la proyección del documento tras el commit.
# @param session Sesión con la transacción que reúne preguntas, estados, vectores,
# decisiones, jobs de juicio y las intenciones de proyección.
# @param job Trabajo generate_chunk persistido con curso, chunk y payload de origen.
# @param result Diccionario cuyo questions contiene el lote completo de preguntas MCQ.
# @param settings Configuración de validación, deduplicación, reintentos, muestreo,
# prioridad de los jueces y rutas de proyección.
# @param embedder Cliente de embeddings usado tanto en reintentos como en el lote nuevo.
# @return Diccionario {"created": list[str], "dropped": list[str],
# "judged_dedup": list[str]} con UUID de altas activas, descartes suspendidos y
# altas remitidas al juez dedup; no incluye los jobs QA ni los efectos de reintentos.
# @exception ResultValidationError Si el origen falta/está retirado/borrado, el job
# está invalidado, difiere un campo presente del snapshot, questions no es una lista
# no vacía o cualquier pregunta incumple _validate_mcq. Aquí no se convierten las
# fuentes obsoletas en ResultConflictError.
# @exception SQLAlchemyError Se propaga por consultas, flush, restricciones o SQL
# del índice vectorial, tanto en reintentos como al procesar el lote nuevo.
# @exception UnsafePathError Se propaga si programar una proyección, incluida la de
# un reintento, encuentra un slug o una ruta de documento incompatibles con el almacén.
# @note No hace commit/rollback ni escribe la proyección al disco. Tras validar el
# lote, los fallos posteriores sí pueden dejar cambios pendientes: el llamador debe
# revertir toda la operación. Los reintentos pueden suspender preguntas existentes
# conservando su progreso; un descarte nuevo conserva pregunta y decisión para su
# reversión, y no se borra historial de otras preguntas durante la deduplicación.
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


## @brief Registra un veredicto QA y programa la proyección si cambia el estado.
# @details Exige verdict="valid" o "invalid" y carga la pregunta indicada por
# job.payload["question_id"]. Guarda previous_status y registra una decisión qa
# con job_id y reasoning convertido a texto, usando cadena vacía para un valor
# ausente o falso. record_judge_decision conserva la situación previa y las huellas
# del contenido; invalid suspende la pregunta y deja source_suspended=False.
# valid solo registra la decisión y no reactiva automáticamente una suspensión.
# Si cambia status, question_document resuelve su documento y se programa su
# proyección cuando existe; una pregunta sin documento también admite el juicio.
# @param session Sesión de la transacción que conservará decisión y cambio de estado.
# @param job Trabajo judge_qa cuyo payload contiene question_id y cuyo id vincula la decisión.
# @param result Diccionario con verdict admitido y reasoning opcional.
# @param settings Configuración de rutas usada si debe programarse la proyección.
# @return Diccionario {"question_id": str, "verdict": str} con el UUID juzgado y
# el veredicto recibido, incluso cuando la pregunta ya tenía el estado resultante.
# @exception ResultValidationError Si verdict no es valid/invalid o la pregunta ya no existe.
# @exception KeyError Si el payload del job carece de question_id; esa infracción
# del contrato del trabajo no se traduce a ResultValidationError.
# @exception SQLAlchemyError Se propaga si fallan consultas, autoflush o persistencia
# solicitada por las operaciones delegadas en la misma sesión.
# @exception UnsafePathError Se propaga al resolver una ruta de proyección insegura
# después de preparar la decisión y el cambio de estado.
# @note No borra la pregunta, su QuestionState ni los registros de repaso. Una
# suspensión repetida conserva la cadena necesaria para revertirla; no confirma ni
# revierte cambios. El llamador debe hacer commit junto con el job o rollback si falla.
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


## @brief Registra el arbitraje dedup sin eliminar preguntas ni historial de repaso.
# @details Admite verdict="duplicate" o "distinct", carga question_id y comprueba
# que related_question_id exista cuando no sea None. Su ausencia se admite para
# jobs heredados. previous_status permite detectar cambios; la decisión dedup
# conserva relación, job_id, reasoning textual, estado previo y huellas de los
# contenidos comparados para hacerla auditable y reversible.
# duplicate suspende la pregunta juzgada y pone source_suspended=False, sin
# modificar el estado de la relacionada. distinct registra el dictamen y no
# reactiva por sí solo preguntas suspendidas. Solo si cambia status se busca el
# documento y se programa su proyección, omitiéndola si no se resuelve documento.
# @param session Sesión con la transacción de la decisión y de la suspensión eventual.
# @param job Trabajo judge_dedup con question_id y related_question_id opcional en payload.
# @param result Diccionario con verdict admitido y reasoning opcional convertido a texto.
# @param settings Configuración de rutas utilizada al programar la proyección.
# @return Diccionario {"question_id": str, "verdict": str} con el UUID de la
# pregunta juzgada y duplicate/distinct, aunque su estado no haya cambiado.
# @exception ResultValidationError Si el veredicto no es duplicate/distinct, falta
# la pregunta juzgada o ya no existe la relacionada cuyo identificador se proporcionó.
# @exception KeyError Si job.payload no contiene question_id; el error del contrato
# del job se propaga sin traducción.
# @exception SQLAlchemyError Se propaga al fallar consultas, autoflush o las
# operaciones de persistencia delegadas dentro de la transacción vigente.
# @exception UnsafePathError Se propaga si el documento que debe reproyectarse
# produce una ruta insegura, después de preparar los cambios en la sesión.
# @note Conserva QuestionState y logs de repaso; las decisiones negativas sucesivas
# mantienen la situación anterior necesaria para una reversión. No hace commit ni
# rollback: el llamador confirma junto con el job o revierte también estos efectos.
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


## @brief Despacha el resultado según el tipo de trabajo y traduce errores de artefactos.
# @details generate_chunk delega la validación completa, deduplicación y altas;
# judge_qa y judge_dedup registran decisiones reversibles. summarize_document y
# update_scratchpad importan store_artifact y guardan Markdown con proyección
# diferida. En esa rama captura primero ArtifactConflictError y lo encadena como
# ResultConflictError; después convierte otros ValueError en ResultValidationError.
# Las ramas de preguntas y jueces propagan sus errores directamente y cualquier
# tipo de trabajo restante se rechaza como resultado inválido.
# @param session Sesión de la transacción del llamador; recibe todos los cambios
# SQL y las intenciones de proyección de la rama elegida.
# @param job Trabajo persistido con type y payload adecuados; su aceptación y la
# comprobación exterior de su estado corresponden al llamador.
# @param result Diccionario del worker con questions, verdict o markdown/text,
# según el contrato de la rama seleccionada.
# @param settings Configuración compartida de validación, generación y proyección.
# @param embedder Cliente de embeddings, utilizado únicamente por generate_chunk.
# @return El diccionario concreto de la rama: listas de UUID created/dropped/
# judged_dedup para generación; question_id/verdict para juicios; o artifact_id
# entero y relative_path para artefactos.
# @exception ResultConflictError Solo en artefactos: hash de documento obsoleto,
# last_job_id posterior, destino sin last_job_id ni base_revision, revisión distinta
# o source_versions de scratchpad desactualizado; conserva ArtifactConflictError como causa.
# @exception ResultValidationError Por tipo desconocido, errores de lote/fuente o
# juicio descritos en sus procesadores, o ValueError de store_artifact por contenido,
# curso, documento o payload inválidos. Los conflictos son su subclase anterior.
# @exception SQLAlchemyError Se propaga desde las consultas o escrituras de cualquier
# rama; no se transforma en error de contenido ni realiza rollback en este nivel.
# @exception KeyError Se propaga desde los juicios si falta question_id en el payload.
# @exception UnsafePathError Se propaga desde la programación de proyecciones de
# preguntas o de sus reintentos; los errores posteriores de publicación se gestionan
# en los callbacks de proyección, cuando el commit ya se ha completado.
# @note No inicia bloqueos, hace commit/rollback ni marca el job como done. La ruta
# receptora mantiene BEGIN IMMEDIATE durante comprobaciones y efectos, acepta el
# job y confirma todo junto; ante error revierte antes de guardar el diagnóstico.
# Que la base de datos confirme no garantiza que el archivo ya se haya publicado:
# las marcas dirty permiten reparar fallos de disco sin volver a ejecutar el worker.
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
