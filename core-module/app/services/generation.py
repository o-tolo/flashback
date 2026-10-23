## @file generation.py
# @brief Construcción del contexto del worker y generación adicional priorizada por cobertura.

"""Contexto compatible del worker: FOCUS actual, BACKGROUND y AVOID."""

from sqlalchemy import select, text

from ..models import Job, Question
from .mcq import is_valid_mcq
from .projection import document_questions
from .stats import coverage


## @brief Construye FOCUS, BACKGROUND y AVOID desde material y vectores ya almacenados.
# @details Ordena los chunks vigentes, toma contexto truncado de sus vecinos y reúne enunciados recientes y
# similares del curso. Evita duplicados de AVOID conservando su orden; no hace inferencia al encolar.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param document Documento persistido que agrupa el material y su procedencia por fragmentos.
# @param chunk Fragmento persistido que aporta contenido, identidad y procedencia.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Diccionario compatible con el worker: content, heading_path, language, background_before/after y
# avoid.
def generation_payload(session, document, chunk, settings):
    # current ordena solo fragmentos vigentes; position localiza los vecinos que aportan contexto, no el FOCUS.
    current = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (c.ordinal, c.id))
    position = next(i for i, c in enumerate(current) if c.id == chunk.id)
    avoid = []
    # AVOID combina enunciados recientes del documento y vecinos vectoriales del curso para reducir repetición.
    # Se consultan vectores ya persistidos: encolar generación no necesita que el servicio remoto esté disponible.
    questions = document_questions(session, document)
    for question in reversed(questions):
        if question.status == "active" and is_valid_mcq(question.payload, settings):
            avoid.append(question.payload["statement"])
            if len(avoid) >= settings.generation_avoid_recent:
                break
    if settings.generation_avoid_recent == 0:
        avoid = []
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
    size = settings.generation_background_chars
    # size limita caracteres de cada vecino; dict.fromkeys desduplica AVOID conservando su orden de preferencia.
    return {"heading_path": chunk.heading_path, "content": chunk.content, "language": document.language,
            "background_before": current[position - 1].content[-size:] if position and size else "",
            "background_after": current[position + 1].content[:size] if position + 1 < len(current) and size else "",
            "avoid": list(dict.fromkeys(avoid))}


## @brief Encola hasta n fragmentos que necesitan más preguntas válidas.
# @details La cobertura compartida cuenta MCQ activas con estado válido; ordena chunks por cobertura, ordinal
# e ID y omite jobs pending/claimed no invalidados. Hace flush de cada alta para devolver sus IDs.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param document Documento persistido que agrupa el material y su procedencia por fragmentos.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param n Máximo de trabajos adicionales, no promesa de n preguntas aceptadas.
# @return Lista de IDs de jobs creados, que puede contener menos de n.
# @note El llamador debe serializar esta selección y confirmar la transacción.
def generate_more(session, document, settings, n):
    # metrics cuenta MCQ repasables por chunk; n limita trabajos, no el número de preguntas que aceptará el Core.
    # Primero se atienden huecos y después menor cobertura, con ordinal/ID como desempates reproducibles.
    metrics = {c["id"]: c["active_questions"] for c in coverage(session, document.course_id, settings)["chunks"]}
    chunks = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (metrics.get(c.id, 0), c.ordinal, c.id))
    jobs = []
    for chunk in chunks:
        if len(jobs) >= n:
            break
        pending = session.scalar(select(Job.id).where(Job.type == "generate_chunk", Job.chunk_id == chunk.id,
                                  Job.invalidated_at.is_(None), Job.status.in_(["pending", "claimed"])).limit(1))
        if pending is not None:
            # Un fragmento ya pendiente o reclamado no recibe otro trabajo durante esta solicitud manual.
            continue
        job = Job(type="generate_chunk", course_id=document.course_id, chunk_id=chunk.id,
                  payload=generation_payload(session, document, chunk, settings), priority=settings.priority_manual)
        session.add(job)
        session.flush()
        jobs.append(job.id)
    return jobs
