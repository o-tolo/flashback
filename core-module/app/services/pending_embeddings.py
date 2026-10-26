## @file pending_embeddings.py
# @brief Recuperación por lotes de vectorización pendiente con la misma política de deduplicación.

"""Reintento diferido sin inferencia local ni procesos en segundo plano."""

from sqlalchemy import select, text

from ..models import Job, Question, utcnow
from .dedup import classify_embedding, insert_question_vector
from .judges import record_judge_decision
from .mcq import is_valid_mcq
from .projection import project_document_questions
from .questions import question_document


## @brief Vectoriza preguntas pendientes sin regenerarlas ni reiniciar su memoria.
# @details Vectoriza hasta limit preguntas y aplica las bandas de dedup. Suspende descartes con auditoría y
# encola judge_dedup para los casos intermedios.
# @param session Sesión para guardar vectores, decisiones y trabajos de arbitraje.
# @param settings Bandas de dedup, reglas MCQ y prioridad del juez.
# @param embedder Adaptador remoto de embeddings; devuelve None cuando la vectorización debe aplazarse.
# @param limit Máximo de registros o elementos a procesar en esta llamada, sin consumir cupo por descargar.
# @return Contadores embedded, suspended, judged y pending del lote atendido.
# @note Hace flush de los efectos pero deja el commit al llamador. Si la GPU no responde conserva pendientes y
# no bloquea el repaso.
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
            verdict = classify_embedding(session, vector, question.course_id, settings, candidate_id=question.id)
            if verdict.action == "drop":
                # Registramos el descarte y actualizamos la proyección para retirar la pregunta suspendida.
                record_judge_decision(session, question, kind="dedup", related_question_id=verdict.related_question_id,
                                      verdict="dropped", reasoning="Deduplicación diferida tras recuperar embeddings")
                document = question_document(session, question)
                if document is not None:
                    project_document_questions(session, document, settings)
                stats["suspended"] += 1
            else:
                insert_question_vector(session, question.id, vector)
                question.embedded_at = utcnow()
                stats["embedded"] += 1
                if verdict.action == "judge":
                    related = session.get(Question, verdict.related_question_id)
                    session.add(Job(type="judge_dedup", course_id=question.course_id, chunk_id=question.chunk_id,
                        priority=settings.priority_judge, payload={"question_id": question.id,
                        "related_question_id": related.id, "statement": question.payload["statement"],
                        "related_statement": related.payload["statement"], "similarity": verdict.similarity}))
                    stats["judged"] += 1
            session.flush()
    return stats
