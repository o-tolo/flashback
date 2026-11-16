## @file prerequisites.py
# @brief Prerrequisitos efectivos de cada pregunta y etiqueta «estate atento», derivados del grafo (G7).
# @details La app no conoce el grafo: recibe por pregunta la lista de preguntas activas de las que depende. Un padre sin
# artefacto activo (stub, nodo sin pregunta, pregunta suspendida, retirada o aún sin verificar) es transparente: se mira a sus
# propios padres. El resultado se guarda en `questions.prerequisites` y `questions.attention` para que los triggers del feed
# (`sync_schema_v2`) lo publiquen en la misma transacción que el cambio del grafo.
"""Aplanado de prerrequisitos (GRAFO.md §8.2) y recálculo automático al confirmar cambios del grafo."""

from collections import defaultdict

from sqlalchemy import event, inspect, select

from ..models import Node, NodeEdge, Question

ATTENTION_FLAG = "prerequisites_dirty"
_WATCHED_NODE_FIELDS = ("status", "provenance")
_WATCHED_QUESTION_FIELDS = ("status", "node_id", "type")


## @brief Calcula `(prerequisitos, atención)` de cada pregunta activa de tipo mcq vinculada a un nodo.
# @param session Sesión desde la que se leen nodos, aristas y preguntas.
# @return Diccionario `question_id → (lista ordenada de question_id, etiqueta o None)`; solo incluye preguntas activas.
def compute(session) -> dict[str, tuple[list[str], str | None]]:
    session.flush()
    active = {node_id: question_id for question_id, node_id in session.execute(
        select(Question.id, Question.node_id).where(Question.node_id.is_not(None), Question.type == "mcq",
                                                    Question.status == "active"))}
    parents, contradicted = defaultdict(list), set()
    for edge in session.scalars(select(NodeEdge)):
        if edge.type == "requires":
            parents[edge.child_id].append(edge.parent_id)
        elif edge.type == "contradicts":
            contradicted.update((edge.parent_id, edge.child_id))
    provenance = {node_id: label for node_id, label in session.execute(select(Node.id, Node.provenance))}

    def resolve(node_id: str, seen: set[str]) -> set[str]:
        found: set[str] = set()
        for parent in parents.get(node_id, ()):
            if parent in seen:
                continue
            seen.add(parent)
            if parent in active:
                found.add(active[parent])
            else:  # transparente: se mira a sus padres
                found |= resolve(parent, seen)
        return found

    result = {}
    for node_id, question_id in active.items():
        label = provenance.get(node_id)
        attention = label if label in ("inferred", "external") else ("conflict" if node_id in contradicted else None)
        result[question_id] = (sorted(resolve(node_id, {node_id}) - {question_id}), attention)
    return result


## @brief Recalcula `prerequisites` y `attention` de las preguntas de nodo y escribe solo las que cambian.
# @details Una pregunta que deja de estar activa pierde ambos campos (su registro del feed ya es una baja).
# @param session Sesión en la que se escribe; el llamador confirma.
# @return Número de preguntas modificadas (cada una genera una revisión nueva en el feed).
def refresh(session) -> int:
    computed = compute(session)
    changed = 0
    for question in session.scalars(select(Question).where(Question.node_id.is_not(None))):
        wanted, attention = computed.get(question.id, ([], None))
        if (question.prerequisites or []) != wanted or question.attention != attention:
            question.prerequisites, question.attention = wanted, attention  # siempre lista: None se guardaría como JSON `null`
            changed += 1
    session.flush()
    return changed


## @brief Marca la sesión para recalcular los prerrequisitos al confirmar (lo usa `add_edge`, que escribe con SQL directo).
def mark_dirty(session) -> None:
    session.info[ATTENTION_FLAG] = True


def _changed(obj, fields) -> bool:
    state = inspect(obj)
    return any(state.attrs[field].history.has_changes() for field in fields)


def _touches_graph(session) -> bool:
    """True si entre los cambios pendientes hay altas, bajas o cambios de estado de nodos, aristas o preguntas de nodo."""
    for group in (session.new, session.deleted):
        if any(isinstance(o, (Node, NodeEdge)) or (isinstance(o, Question) and o.node_id is not None) for o in group):
            return True
    return any((isinstance(obj, Node) and _changed(obj, _WATCHED_NODE_FIELDS)) or (
        isinstance(obj, Question) and (obj.node_id is not None or _changed(obj, ("node_id",)))
        and _changed(obj, _WATCHED_QUESTION_FIELDS)) for obj in session.dirty)


## @brief Recalcula prerrequisitos justo antes de cada commit si algún cambio del grafo o de una pregunta de nodo lo exige.
# @details Detecta altas, bajas y cambios de estado de nodos y preguntas de nodo, y aristas ORM; las aristas creadas con SQL
# directo llaman a `mark_dirty`. Cambiar solo `prerequisites` o `attention` no vuelve a marcar (evita el bucle). Si no hay
# cambios del grafo no vuelca nada: el commit sigue su curso normal.
# @param factory Factoría de sesiones del Core.
def install_prerequisite_events(factory) -> None:
    @event.listens_for(factory, "before_flush")
    def before_flush(session, _context, _instances):
        if not session.info.get(ATTENTION_FLAG) and _touches_graph(session):
            session.info[ATTENTION_FLAG] = True

    @event.listens_for(factory, "before_commit")
    def before_commit(session):
        if session.in_nested_transaction() or not (session.info.get(ATTENTION_FLAG) or _touches_graph(session)):
            return
        session.flush()  # `commit` vuelca después de este evento; la recomputación debe ver ya los cambios escritos
        session.info.pop(ATTENTION_FLAG, None)
        refresh(session)
        session.info.pop(ATTENTION_FLAG, None)  # el flush interno volvió a ver los mismos cambios: ya están aplicados

    @event.listens_for(factory, "after_rollback")
    def after_rollback(session):
        if not session.in_nested_transaction():
            session.info.pop(ATTENTION_FLAG, None)
