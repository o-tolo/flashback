## @file generation.py
# @brief Construcción del contexto del worker y generación adicional priorizada por cobertura.

"""Contexto compatible del worker: FOCUS actual, BACKGROUND y AVOID."""

from sqlalchemy import func, select, text

from ..models import DocumentChunk, Job, Question
from .journal import estimate_tokens
from .mcq import is_valid_mcq
from .projection import document_questions
from .stats import coverage


## @brief Enunciados que la IA no debe repetir al generar preguntas de un fragmento.
# @details Primero las preguntas del propio fragmento y después las más recientes del documento
# (settings.generation_avoid_recent), contando las activas y las pendientes de verificar: estas últimas son lo que
# acaban de generar los trabajos anteriores. Si hay vectores, se añaden las más parecidas al fragmento.
# @param session Sesión del catálogo.
# @param document Documento al que pertenece el fragmento.
# @param chunk Fragmento FOCUS para el que se generará.
# @param settings Límites generation_avoid_recent y generation_avoid_similar.
# @return Lista de enunciados sin repetir, en orden de relevancia.
# @note Se calcula al crear el trabajo y se vuelve a calcular al reclamarlo, para ver lo ocurrido entre medias.
AVOID_STATES = ("active", "pending_verification")


def build_avoid(session, document, chunk, settings):
    questions = [q for q in document_questions(session, document)
                 if q.status in AVOID_STATES and is_valid_mcq(q.payload, settings)]
    avoid = [q.payload["statement"] for q in questions if q.chunk_id == chunk.id]
    recent = []
    for question in reversed(questions):
        if len(recent) >= settings.generation_avoid_recent:
            break
        recent.append(question.payload["statement"])
    avoid += recent
    vector = session.execute(text("SELECT embedding FROM vec_chunks WHERE rowid=:id"), {"id": chunk.id}).scalar()
    if vector is not None and settings.generation_avoid_similar:
        ids = session.execute(text("""SELECT q.id FROM questions q JOIN vec_questions v ON v.question_id=q.id
            WHERE q.course_id=:course AND q.status='active'
            ORDER BY vec_distance_cosine(v.embedding,:vec),q.id LIMIT :limit"""),
            {"course": document.course_id, "vec": vector, "limit": settings.generation_avoid_similar}).scalars()
        for question_id in ids:
            question = session.get(Question, question_id)
            if is_valid_mcq(question.payload, settings):
                avoid.append(question.payload["statement"])
    return list(dict.fromkeys(avoid))


## @brief Sustituye la lista `avoid` de un trabajo de generación por la del momento de reclamarlo.
# @param session Sesión del catálogo.
# @param job Trabajo reclamado.
# @param settings Configuración de generación.
# @return Copia del payload con `avoid` actualizado; el payload original si el fragmento ya no existe.
def refresh_avoid(session, job, settings):
    data = dict(job.payload)
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document is None:
        return data
    data["avoid"] = build_avoid(session, chunk.document, chunk, settings)
    return data


## @brief Construye FOCUS, BACKGROUND y AVOID desde material y vectores ya almacenados.
# @details Reúne el fragmento actual, sus vecinos y los enunciados que evitar. Usa vectores ya guardados para
# añadir preguntas similares del curso.
# @param session Sesión para consultar preguntas y vectores del curso.
# @param document Documento que aporta idioma y preguntas recientes.
# @param chunk Fragmento FOCUS cuya posición determina el contexto anterior y posterior.
# @param settings Límites de enunciados AVOID y caracteres de contexto.
# @return Diccionario compatible con el worker: content, heading_path, language, background_before/after y
# avoid.
def generation_payload(session, document, chunk, settings):
    # Ordenamos los fragmentos vigentes y localizamos el actual para tomar sus vecinos.
    current = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (c.ordinal, c.id))
    position = next(i for i, c in enumerate(current) if c.id == chunk.id)
    avoid = build_avoid(session, document, chunk, settings)
    size = settings.generation_neighbor_chars
    tokens = estimate_tokens(chunk.content)
    target = max(1, min(settings.question_max_per_chunk, round(tokens / settings.question_tokens_per_q)))
    before = current[position - 1] if position else None
    after = current[position + 1] if position + 1 < len(current) else None
    parent_intro = "\n\n".join(c.content for c in current
        if c.heading_path == chunk.parent_path and c.parent_path != chunk.parent_path)
    return {"heading_path": chunk.heading_path, "content": chunk.content, "language": document.language,
            "part": chunk.part, "parts": chunk.parts, "parent_intro": parent_intro[:settings.generation_parent_intro_chars],
            "background_before": before.content[-size:] if before and before.parent_path == chunk.parent_path and size else "",
            "background_after": after.content[:size] if after and after.parent_path == chunk.parent_path and size else "",
            "avoid": avoid, "target_count": target}


## @brief Encola hasta n fragmentos que necesitan más preguntas válidas.
# @details Ordena los fragmentos por cobertura, ordinal e ID. Encola hasta n trabajos nuevos y omite los que
# ya tienen generación pendiente.
# @param session Sesión donde se consultan la cobertura y los trabajos y se añaden nuevas altas.
# @param document Documento al que pertenecen los fragmentos y las preguntas.
# @param settings Límites de contexto y prioridad de la generación manual.
# @param n Máximo de trabajos adicionales, no promesa de n preguntas aceptadas.
# @return Lista de IDs de jobs creados, que puede contener menos de n.
# @note El llamador debe serializar esta selección y confirmar la transacción.
def generate_more(session, document, settings, n):
    # Contamos las MCQ válidas por fragmento para atender primero los huecos de cobertura.
    metrics = {c["id"]: c["active_questions"] for c in coverage(session, document.course_id, settings)["chunks"]}
    chunks = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (metrics.get(c.id, 0), c.ordinal, c.id))
    jobs = []
    for chunk in chunks:
        if len(jobs) >= n:
            break
        active_count = session.scalar(select(func.count(Question.id)).where(
            Question.chunk_id == chunk.id, Question.status == "active"))
        if active_count >= settings.question_max_active_per_chunk:
            continue
        pending = session.scalar(select(Job.id).where(Job.type == "generate_questions", Job.chunk_id == chunk.id,
                                  Job.invalidated_at.is_(None), Job.status.in_(["pending", "claimed"])).limit(1))
        if pending is not None:
            # Si ya hay un trabajo pending o claimed, pasamos al siguiente fragmento.
            continue
        job = Job(type="generate_questions", profile="generate", course_id=document.course_id, chunk_id=chunk.id,
                  payload=generation_payload(session, document, chunk, settings), priority=settings.priority_manual)
        session.add(job)
        session.flush()
        jobs.append(job.id)
    return jobs
