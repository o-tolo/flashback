## @file dedup.py
# @brief Deduplicación por similitud coseno dentro de una asignatura, con vectorización diferible.

"""Deduplicación por bandas de similitud coseno (decisión 12).

> drop  → descarte automático, registrado en judge_decisions
judge–drop → trabajo judge_dedup para arbitraje del LLM (auditable)
< judge → aceptación directa

Solo contra preguntas de la misma asignatura. Si el servicio de embeddings no
responde, la pregunta se acepta con `embedded_at` NULL (reintento perezoso).
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Question, utcnow
from .embeddings import EmbeddingClient
from .mcq import is_valid_mcq, normalize_option

## @brief Constante histórica de 20 candidatos; la búsqueda actual ordena vecinos del curso sin aplicar este
# límite.
KNN_CANDIDATES = 20


## @brief Describe la decisión de deduplicación sin ejecutar el alta.
# @details Reúne la acción, el vecino y el vector que necesita el pipeline para guardar la decisión.
@dataclass
class DedupVerdict:
    ## @brief Resultado de bandas: accept crea material, judge solicita arbitraje y drop provoca descarte
    # auditable.
    action: str  # "accept" | "judge" | "drop"
    ## @brief UUID del vecino más similar válido; None cuando no hay una comparación disponible.
    related_question_id: str | None = None
    ## @brief Similitud coseno como 1-distancia; None si no se pudo comparar con ningún vecino.
    similarity: float | None = None
    ## @brief Vector reutilizable para insertar la pregunta aceptada sin volver a llamar al servicio remoto.
    embedding: list[float] | None = None


## @brief Vectoriza un enunciado y determina si aceptarlo, arbitrarlo o descartarlo.
# @details Solicita el vector y lo compara dentro del curso. Si embeddings devuelve None, acepta sin vector
# para reintentarlo después.
# @param session Sesión para buscar vecinos del curso.
# @param text_to_check Enunciado de la pregunta candidata, enviado al servicio remoto con el prefijo de
# documento.
# @param course_id Identificador entero de la asignatura que delimita los datos de la operación.
# @param settings Umbrales de similitud y límites de validez MCQ.
# @param embedder Adaptador remoto de embeddings; devuelve None cuando la vectorización debe aplazarse.
# @return DedupVerdict con acción, vecino, similitud y vector cuando existe.
def check_duplicate(
    session: Session,
    text_to_check: str,
    course_id: int,
    settings: Settings,
    embedder: EmbeddingClient,
) -> DedupVerdict:
    # Si faltan vectores, aceptamos la pregunta y aplazamos la comparación.
    exact = exact_duplicate(session, text_to_check, course_id, settings)
    if exact is not None:
        return DedupVerdict(action="drop", related_question_id=exact, similarity=1.0)
    vectors = embedder.embed([text_to_check])
    if vectors is None:
        return DedupVerdict(action="accept")  # diferido: embedded_at queda NULL
    embedding = vectors[0]
    return classify_embedding(session, embedding, course_id, settings)


## @brief Clasifica un vector frente a preguntas activas válidas del mismo curso.
# @details Recorre vecinos por distancia, omitiendo la propia pregunta, MCQ inválidas y parejas aprobadas. Usa
# el primer vecino válido para decidir accept, judge o drop.
# @param session Sesión que consulta vec_questions y las reversiones de dedup.
# @param embedding Vector ya calculado con la dimensión de vec_questions.
# @param course_id Identificador entero de la asignatura que delimita los datos de la operación.
# @param settings Umbrales dedup_drop_threshold y dedup_judge_threshold, y reglas de validez MCQ.
# @param candidate_id UUID opcional de una pregunta pendiente que se reintenta; activa exclusión propia y
# protección de reversiones.
# @return DedupVerdict; sin vecino elegible devuelve accept conservando el vector.
# @note No confirma la transacción ni inserta por sí misma la pregunta candidata.
def exact_duplicate(session: Session, statement: str, course_id: int, settings: Settings) -> str | None:
    """Única causa de descarte directo (D12): igualdad exacta tras normalizar."""
    from sqlalchemy import select
    key = normalize_option(statement)
    for other in session.scalars(select(Question).where(
            Question.course_id == course_id, Question.status == "active", Question.type == "mcq")):
        if is_valid_mcq(other.payload, settings) and normalize_option(other.payload["statement"]) == key:
            return other.id
    return None


def classify_embedding(session, embedding, course_id, settings, candidate_id=None):

    # Buscamos vecinos del mismo curso antes de ordenar por distancia.
    rows = session.execute(
        text(
            "SELECT v.question_id, vec_distance_cosine(v.embedding, :vec) AS distance "
            "FROM vec_questions v JOIN questions q ON q.id=v.question_id "
            "WHERE q.course_id=:course_id AND q.status='active' AND q.type='mcq' "
            "ORDER BY distance, q.id"
        ),
        {"vec": str(embedding), "course_id": course_id},
    ).fetchall()

    best: tuple[str, float] | None = None
    candidate = session.get(Question, candidate_id) if candidate_id is not None else None
    for question_id, distance in rows:
        if question_id == candidate_id:
            continue
        other = session.get(Question, question_id)
        if other is None or other.course_id != course_id or not is_valid_mcq(other.payload, settings):
            continue
        if candidate is not None:
            from .judges import dedup_pair_is_exempt
            if dedup_pair_is_exempt(session, candidate, other):
                continue
        similarity = 1.0 - distance
        if best is None or similarity > best[1]:
            best = (question_id, similarity)
            break  # SQL ordena por distancia; el primer candidato válido es el mejor.

    if best is None:
        return DedupVerdict(action="accept", embedding=embedding)
    related_id, sim = best
    # Convertimos distancia en similitud con 1 - distance y aplicamos los umbrales de dedup.
    if sim >= settings.dedup_judge_threshold:
        return DedupVerdict("judge", related_id, sim, embedding)
    return DedupVerdict("accept", related_id, sim, embedding)


## @brief Inserta un vector y su referencia al UUID estable de la pregunta.
# @details Guarda embedding junto al UUID de la pregunta en vec_questions; el llamador confirma el cambio.
# @param session Sesión donde se inserta el vector de la pregunta.
# @param question_id UUID textual estable de la pregunta afectada.
# @param embedding Vector numérico validado de la dimensión configurada.
def insert_question_vector(session: Session, question_id: str, embedding: list[float]) -> None:
    session.execute(
        text("INSERT INTO vec_questions (question_id, embedding) VALUES (:qid, :vec)"),
        {"qid": question_id, "vec": str(embedding)},
    )


## @brief Inserta el vector de un fragmento usando su ID como rowid.
# @details Guarda embedding en vec_chunks con chunk_id como rowid.
# @param session Sesión donde se inserta el vector del fragmento.
# @param chunk_id ID persistido del DocumentChunk que ocupará el rowid de vec_chunks.
# @param embedding Vector numérico del contenido del fragmento.
def insert_chunk_vector(session: Session, chunk_id: int, embedding: list[float]) -> None:
    session.execute(
        text("INSERT INTO vec_chunks (rowid, embedding) VALUES (:cid, :vec)"),
        {"cid": chunk_id, "vec": str(embedding)},
    )


## @brief Marca el contenido como vectorizado después de insertar su vector.
# @details Asigna when a embedded_at o utiliza utcnow() si no se proporcionó una fecha.
# @param obj Pregunta o fragmento con atributo embedded_at.
# @param when Instante opcional que se guardará en el marcador; None usa utcnow().
def mark_embedded(obj, when: datetime | None = None) -> None:
    obj.embedded_at = when or utcnow()
