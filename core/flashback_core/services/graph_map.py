"""Datos para el mapa visual del grafo de conceptos (`/ui/graph/map`): nodos legibles, aristas, niveles y estado de estudio; solo lectura."""
from collections import deque

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..models import Course, Node, Question, QuestionState
from .planning import Gate, blocked_new

## @brief Estados de nodo que se dibujan: los duplicados y rechazados no forman parte del grafo útil.
MAP_STATUSES = ("active", "stub", "candidate")
## @brief Orden de preferencia del estado de la pregunta que se enlaza desde un nodo (hay una por tipo de pregunta).
QUESTION_ORDER = {"active": 0, "flagged": 1, "pending_verification": 2, "suspended": 3, "retired": 4}


## @brief Nivel jerárquico de cada nodo: 0 si no necesita nada; si no, 1 + el mayor nivel de sus prerrequisitos.
# @details Recorrido por orden topológico (Kahn). Si hubiera un ciclo `requires` (no debería), sus nodos reciben el nivel que
# les dan los prerrequisitos ya resueltos más uno, para que el mapa siempre se pueda dibujar.
# @param ids Ids de los nodos que se dibujan.
# @param edges Pares (prerrequisito, concepto que lo necesita) entre esos nodos.
# @return Mapa id → nivel.
def hierarchy_levels(ids, edges) -> dict[str, int]:
    children = {i: [] for i in ids}
    pending = {i: 0 for i in ids}
    for parent, child in edges:
        children[parent].append(child)
        pending[child] += 1
    level = {i: 0 for i in ids}
    queue = deque(i for i in ids if pending[i] == 0)
    done = set()
    while queue or len(done) < len(level):
        if not queue:  # ciclo: se rompe por el nodo con menos prerrequisitos sin resolver
            queue.append(min((i for i in level if i not in done), key=lambda i: (pending[i], level[i], i)))
            pending[queue[0]] = 0
        node = queue.popleft()
        if node in done:
            continue
        done.add(node)
        for child in children[node]:
            level[child] = max(level[child], level[node] + 1)
            pending[child] -= 1
            if pending[child] <= 0 and child not in done:
                queue.append(child)
    return level


## @brief Estado de estudio de un nodo según su pregunta activa y los desbloqueos del grafo.
# @return `unlocked` (acertada alguna vez), `learning` (respondida pero nunca acertada), `blocked` (nueva y con algún prerrequisito sin
# acertar), `available` (nueva y desbloqueada) o `none` (sin pregunta activa).
def study_status(question_status, state, blocked):
    if question_status != "active" or state is None:
        return "none"
    if state.unlocked_at is not None:
        return "unlocked"
    if state.reps > 0:
        return "learning"
    return "blocked" if blocked else "available"


## @brief Fecha UTC sin zona de la BD como texto ISO con «Z», o None.
def iso(value):
    return value.isoformat() + "Z" if value else None


## @brief Conceptos y prerrequisitos del grafo, con la pregunta, el nivel y el estado de estudio de cada concepto.
# @param session Sesión de solo lectura.
# @return {"courses", "levels", "nodes", "edges"}: cada arista `{"s", "t"}` va del prerrequisito `s` al concepto `t` que lo necesita.
def graph_map(session: Session) -> dict:
    courses = {c.id: c.slug for c in session.scalars(select(Course))}
    nodes = session.execute(select(Node.id, Node.name, Node.claim, Node.semantic_type, Node.status, Node.provenance, Node.course_id)
                            .where(Node.status.in_(MAP_STATUSES)).order_by(Node.name)).all()
    best: dict[str, tuple[int, str, str, QuestionState | None]] = {}
    gates: dict[str, Gate] = {}
    for node_id, question, state in session.execute(select(Question.node_id, Question, QuestionState)
                                                    .outerjoin(QuestionState, QuestionState.question_id == Question.id)
                                                    .where(Question.node_id.is_not(None))):
        rank = QUESTION_ORDER.get(question.status, 9)
        if node_id not in best or rank < best[node_id][0]:
            best[node_id] = (rank, question.id, question.status, state)
        if question.status == "active" and state is not None:
            is_new = state.state == "new" and state.reps == 0 and state.last_review is None
            gates[question.id] = Gate(question.id, is_new, state.last_review, state.unlocked_at, state.last_correct, list(question.prerequisites or []))
    blocked = blocked_new(gates)
    ids = {n.id for n in nodes}
    edges = [(parent, child) for parent, child in session.execute(text("SELECT parent_id, child_id FROM node_edges WHERE type='requires'"))
             if parent in ids and child in ids]
    level = hierarchy_levels([n.id for n in nodes], edges)

    def study(node_id):
        if node_id not in best:
            return None
        _, question_id, status, state = best[node_id]
        kind = study_status(status, state, question_id in blocked)
        if kind == "none" or state is None:
            return {"status": kind}
        return {"status": kind, "reps": state.reps, "lapses": state.lapses, "last_correct": state.last_correct,
                "last_review": iso(state.last_review), "due": iso(state.due), "unlocked_at": iso(state.unlocked_at)}

    return {"courses": sorted(set(courses[n.course_id] for n in nodes if n.course_id in courses)),
            "levels": max(level.values(), default=-1) + 1,
            "nodes": [{"id": n.id, "name": n.name, "claim": n.claim, "type": n.semantic_type, "status": n.status, "provenance": n.provenance,
                       "course": courses.get(n.course_id), "level": level[n.id],
                       "question": ({"id": best[n.id][1], "status": best[n.id][2]} if n.id in best else None),
                       "study": study(n.id) or {"status": "none"}}
                      for n in nodes],
            "edges": [{"s": parent, "t": child} for parent, child in edges]}
