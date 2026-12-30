## @file pending_embeddings.py
# @brief Recuperación por lotes de vectorización pendiente con la misma política de deduplicación.

"""Reintento diferido sin inferencia local ni procesos en segundo plano."""

from sqlalchemy import select, text

from ..models import Question, utcnow
from .dedup import insert_question_vector
from .mcq import is_valid_mcq


def retry_questions(session, settings, embedder, limit=100):
    # Reunimos en pending las MCQ activas que todavía necesitan vector.
    stats = {"embedded": 0, "suspended": 0, "judged": 0, "pending": 0}
    pending = []
    for question in session.scalars(select(Question).where(Question.status == "active",
        Question.type == "mcq", Question.embedded_at.is_(None)).order_by(Question.created_at, Question.id).limit(limit)):
        if not is_valid_mcq(question.payload, settings):
            continue
        existing = session.execute(text("SELECT rowid FROM vec_questions WHERE question_id=:id LIMIT 1"), {"id": question.id}).first()
        if existing:
            # Si el vector ya existe, reparamos únicamente embedded_at.
            question.embedded_at = utcnow()
        else:
            pending.append(question)
    if pending:
        # Solicitamos los vectores en un lote y comparamos cada pregunta con los ya insertados.
        vectors = embedder.embed([q.payload["statement"] for q in pending])
        if vectors is None:
            stats["pending"] = len(pending)
            return stats
        for question, vector in zip(pending, vectors):
            insert_question_vector(session, question.id, vector)
            question.embedded_at = utcnow()
            stats["embedded"] += 1
            session.flush()
    return stats


## @brief Vectoriza fragmentos vigentes sin vector, en peticiones pequeñas.
# @details Tras `reindex-embeddings` los fragmentos solo se vectorizaban al reingerir el documento, en una única petición con todos
# sus fragmentos; en CPU eso supera el timeout del cliente y quedaban sin vector para siempre (la recuperación de `link_parents` se
# degradaba a BM25 más encabezado). Aquí cada petición lleva como mucho `settings.embedding_batch` fragmentos.
# @param limit Fragmentos máximos de esta llamada; None procesa todos los pendientes.
# @return `{"embedded": n, "pending": m}`; `pending` > 0 si el servicio no respondió (el resto sigue pendiente).
def retry_chunks(session, settings, embedder, limit=None):
    from ..models import Document, DocumentChunk
    from .dedup import insert_chunk_vector, mark_embedded
    stats = {"embedded": 0, "pending": 0}
    query = select(DocumentChunk).join(Document, Document.id == DocumentChunk.document_id).where(
        DocumentChunk.retired_at.is_(None), Document.deleted_at.is_(None), DocumentChunk.embedded_at.is_(None)
    ).order_by(DocumentChunk.id)
    chunks = list(session.scalars(query.limit(limit) if limit else query))
    for start in range(0, len(chunks), settings.embedding_batch):
        batch = chunks[start:start + settings.embedding_batch]
        vectors = embedder.embed([chunk.content for chunk in batch])
        if vectors is None:
            stats["pending"] = len(chunks) - start
            return stats
        for chunk, vector in zip(batch, vectors):
            if not session.execute(text("SELECT 1 FROM vec_chunks WHERE rowid=:id LIMIT 1"), {"id": chunk.id}).first():
                insert_chunk_vector(session, chunk.id, vector)
            mark_embedded(chunk)
            stats["embedded"] += 1
        session.flush()
    return stats
