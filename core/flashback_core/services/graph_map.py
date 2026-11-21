"""Datos para el mapa visual del grafo de conceptos (`/ui/graph/map`): nodos legibles y aristas, solo lectura."""
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import Course, Node, Question

## @brief Estados de nodo que se dibujan: los duplicados y rechazados no forman parte del grafo útil.
MAP_STATUSES = ("active", "stub", "candidate")
## @brief Orden de preferencia del estado de la pregunta que se enlaza desde un nodo (hay una por tipo de pregunta).
QUESTION_ORDER = {"active": 0, "flagged": 1, "pending_verification": 2, "suspended": 3, "retired": 4}


## @brief Conceptos y prerrequisitos del grafo, con la pregunta de cada concepto.
# @param session Sesión de solo lectura.
# @return {"courses", "nodes", "edges"}: cada arista `{"s", "t"}` va del prerrequisito `s` al concepto `t` que lo necesita.
def graph_map(session: Session) -> dict:
    courses = {c.id: c.slug for c in session.scalars(select(Course))}
    nodes = session.execute(select(Node.id, Node.name, Node.claim, Node.semantic_type, Node.status, Node.provenance, Node.course_id)
                            .where(Node.status.in_(MAP_STATUSES)).order_by(Node.name)).all()
    best: dict[str, tuple[int, str, str]] = {}
    for node_id, question_id, status in session.execute(select(Question.node_id, Question.id, Question.status).where(Question.node_id.is_not(None))):
        rank = QUESTION_ORDER.get(status, 9)
        if node_id not in best or rank < best[node_id][0]:
            best[node_id] = (rank, question_id, status)
    ids = {n.id for n in nodes}
    edges = [{"s": parent, "t": child} for parent, child in session.execute(text("SELECT parent_id, child_id FROM node_edges WHERE type='requires'"))
             if parent in ids and child in ids]
    return {"courses": sorted(set(courses[n.course_id] for n in nodes if n.course_id in courses)),
            "nodes": [{"id": n.id, "name": n.name, "claim": n.claim, "type": n.semantic_type, "status": n.status, "provenance": n.provenance,
                       "course": courses.get(n.course_id), "question": ({"id": best[n.id][1], "status": best[n.id][2]} if n.id in best else None)}
                      for n in nodes],
            "edges": edges}
