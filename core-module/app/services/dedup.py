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
from .mcq import is_valid_mcq

## @brief Constante histórica de 20 candidatos; la búsqueda actual ordena vecinos del curso sin aplicar este
# límite.
KNN_CANDIDATES = 20


## @brief Describe la decisión de deduplicación sin ejecutar el alta.
# @details Agrupa acción, evidencia de vecino y vector para que el pipeline aplique efectos y auditoría en su
# propia transacción.
@dataclass
class DedupVerdict:
    # action decide alta/arbitraje/descarte; related_question_id identifica el vecino y similarity su cercanía.
    # embedding reutiliza el vector calculado para que aceptar una pregunta no implique otra llamada remota.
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
# @details Si el adaptador no responde devuelve accept sin vector, dejando el reintento para más tarde. Con
# vector disponible delega la comparación a classify_embedding sin crear preguntas por sí misma.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param text_to_check Enunciado de la pregunta candidata, enviado al servicio remoto con el prefijo de
# documento.
# @param course_id Identificador entero de la asignatura que delimita los datos de la operación.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param embedder Adaptador remoto de embeddings; devuelve None cuando la vectorización debe aplazarse.
# @return DedupVerdict con acción, vecino, similitud y vector cuando existe.
def check_duplicate(
    session: Session,
    text_to_check: str,
    course_id: int,
    settings: Settings,
    embedder: EmbeddingClient,
) -> DedupVerdict:
    # La ausencia de embeddings permite aceptar contenido: la comparación se aplaza hasta recuperar el servicio.
    vectors = embedder.embed([text_to_check])
    if vectors is None:
        return DedupVerdict(action="accept")  # diferido: embedded_at queda NULL
    embedding = vectors[0]
    return classify_embedding(session, embedding, course_id, settings)


## @brief Clasifica un vector frente a preguntas activas válidas del mismo curso.
# @details Filtra el curso antes de ordenar por distancia; descarta la propia pregunta, MCQ inválidas y
# parejas exentas por reversión. El primer vecino válido fija sim=1-distancia: >drop descarta y >=judge
# solicita arbitraje.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param embedding Vector ya calculado con la dimensión de vec_questions.
# @param course_id Identificador entero de la asignatura que delimita los datos de la operación.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param candidate_id UUID opcional de una pregunta pendiente que se reintenta; activa exclusión propia y
# protección de reversiones.
# @return DedupVerdict; sin vecino elegible devuelve accept conservando el vector.
# @note No confirma la transacción ni inserta por sí misma la pregunta candidata.
def classify_embedding(session, embedding, course_id, settings, candidate_id=None):

    # Se filtra por curso antes de ordenar vecinos para que otras asignaturas no oculten duplicados propios.
    # candidate_id distingue un reintento de una pregunta existente y permite respetar reversiones del administrador.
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
    # Coseno se expresa como 1-distancia: por encima de drop se descarta; desde judge se pide arbitraje.
    if sim > settings.dedup_drop_threshold:
        return DedupVerdict("drop", related_id, sim, embedding)
    if sim >= settings.dedup_judge_threshold:
        return DedupVerdict("judge", related_id, sim, embedding)
    return DedupVerdict("accept", related_id, sim, embedding)


## @brief Inserta un vector y su referencia al UUID estable de la pregunta.
# @details Serializa la lista como entrada de vec0. El llamador debe evitar duplicados y confirmar
# conjuntamente el contenido y su marcador embedded_at.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param question_id UUID textual estable de la pregunta afectada.
# @param embedding Vector numérico validado de la dimensión configurada.
# @return None; inserción pendiente en la transacción recibida.
def insert_question_vector(session: Session, question_id: str, embedding: list[float]) -> None:
    # question_id enlaza el índice virtual con el UUID estable; la transacción exterior confirma ambos datos.
    session.execute(
        text("INSERT INTO vec_questions (question_id, embedding) VALUES (:qid, :vec)"),
        {"qid": question_id, "vec": str(embedding)},
    )


## @brief Inserta el vector de un fragmento usando su ID como rowid.
# @details La identidad compartida permite recuperar contexto y limpiar índices sin una tabla puente; no
# ejecuta un upsert ni elimina un vector anterior.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param chunk_id ID persistido del DocumentChunk que ocupará el rowid de vec_chunks.
# @param embedding Vector numérico del contenido del fragmento.
# @return None; inserción pendiente en la transacción recibida.
def insert_chunk_vector(session: Session, chunk_id: int, embedding: list[float]) -> None:
    # El rowid de vec_chunks reutiliza el ID del fragmento para limpiar o recuperar su vector sin tabla puente.
    session.execute(
        text("INSERT INTO vec_chunks (rowid, embedding) VALUES (:cid, :vec)"),
        {"cid": chunk_id, "vec": str(embedding)},
    )


## @brief Marca el contenido como vectorizado después de insertar su vector.
# @details Usa when si se proporcionó o el instante UTC actual de utcnow; no escribe el vector ni confirma la
# sesión.
# @param obj Pregunta o fragmento con atributo embedded_at.
# @param when Instante opcional que se guardará en el marcador; None usa utcnow().
# @return None; modifica embedded_at del objeto recibido.
def mark_embedded(obj, when: datetime | None = None) -> None:
    # El marcador evita reintentar vectorizaciones completadas; when permite fijar una hora de referencia común.
    obj.embedded_at = when or utcnow()
