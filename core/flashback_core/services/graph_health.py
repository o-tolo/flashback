## @file graph_health.py
# @brief Salud del grafo de conocimiento: forma, procedencia, bloqueo, preguntas atascadas y coste en tokens (G9).
# @details Todo sale de SQL (más un recorrido en memoria para la profundidad), sin LLM. Mide la FORMA del grafo, no la calidad de
# cada nodo: sirve para comparar versiones de prompt reprocesando el mismo apunte y para ver si el pipeline se atasca.
"""Métricas del grafo (GRAFO.md §11) para el CLI `graph stats`, `GET /admin/graph` y `/ui/graph`."""

from collections import defaultdict

from sqlalchemy import select, text

from ..models import Question, QuestionState
from .planning import Gate, blocked_new
from .verification import waiting_questions

## @brief Hijos mínimos para llamar «concentrador» a un nodo (muchos nodos dependen de él).
HUB_MIN_CHILDREN = 4
## @brief Trabajos que forman el coste del grafo. verify_questions y fix_question incluyen las preguntas de nodo.
GRAPH_JOB_KINDS = ("extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "link_parents", "node_question",
                   "verify_questions", "fix_question")


def _pairs(session, sql, **params) -> dict:
    return {("—" if key is None else key): value for key, value in session.execute(text(sql), params).fetchall()}


def _scalar(session, sql, **params):
    return session.execute(text(sql), params).scalar() or 0


def _ratio(part, whole):
    return round(part / whole, 4) if whole else None


## @brief Profundidad de cada nodo: longitud de la cadena `requires` más larga desde una raíz (una raíz tiene profundidad 0).
# @param parents Mapa hijo → padres, solo con nodos vivos (active o stub).
# @param nodes Ids de los nodos cuya profundidad se quiere.
def _depths(parents: dict[str, list[str]], nodes: list[str]) -> dict[str, int]:
    memo: dict[str, int] = {}

    def depth(node: str, path: frozenset) -> int:
        if node in memo:
            return memo[node]
        found = [depth(p, path | {node}) + 1 for p in parents.get(node, ()) if p not in path]
        memo[node] = max(found, default=0)
        return memo[node]

    return {node: depth(node, frozenset()) for node in nodes}


def _shape(session) -> dict:
    live = {row[0]: row[1] for row in session.execute(text("SELECT id, status FROM nodes WHERE status IN ('active','stub')"))}
    parents, children = defaultdict(list), defaultdict(int)
    for parent, child in session.execute(text("SELECT parent_id, child_id FROM node_edges WHERE type='requires'")):
        if parent in live and child in live:
            parents[child].append(parent)
            children[parent] += 1
    active = [node for node, status in live.items() if status == "active"]
    depths = _depths(parents, active)
    subjects = {row[0] for row in session.execute(text("SELECT DISTINCT node_id FROM node_subjects"))}
    kinds = {row[0]: row[1] for row in session.execute(text("SELECT id, semantic_type FROM nodes WHERE status='active'"))}
    orphans = [node for node in active if node not in parents]
    per_chunk = list(_pairs(session, "SELECT chunk_id, COUNT(*) FROM nodes WHERE status='active' AND chunk_id IS NOT NULL "
                                     "GROUP BY chunk_id").values())
    return {
        "leaves": sum(1 for node in active if not children[node]),
        "with_children": sum(1 for node in active if children[node]),
        "hubs": sum(1 for node in active if children[node] >= HUB_MIN_CHILDREN),
        "max_children": max((children[node] for node in active), default=0),
        "depth_mean": round(sum(depths.values()) / len(depths), 2) if depths else None,
        "depth_max": max(depths.values(), default=0),
        "orphans": {"total": len(orphans),
                    "definitions": sum(1 for node in orphans if kinds.get(node) == "definition"),
                    "non_definitions": sum(1 for node in orphans if kinds.get(node) != "definition"),
                    "with_subjects": sum(1 for node in orphans if node in subjects),
                    "without_subjects": sum(1 for node in orphans if node not in subjects)},
        "chunks_with_nodes": len(per_chunk),
        "nodes_per_chunk_mean": round(sum(per_chunk) / len(per_chunk), 2) if per_chunk else None,
        "nodes_per_chunk_max": max(per_chunk, default=0),
    }


def _questions(session) -> dict:
    states = {s.question_id: s for s in session.scalars(select(QuestionState))}
    gates, attention = {}, defaultdict(int)
    for question in session.scalars(select(Question).where(Question.node_id.is_not(None), Question.type == "mcq",
                                                           Question.status == "active")):
        state = states.get(question.id)
        if state is None:
            continue
        new = state.state == "new" and state.reps == 0 and state.last_review is None
        gates[question.id] = Gate(question.id, new, state.last_review, state.unlocked_at, state.last_correct,
                                  list(question.prerequisites or []))
        if question.attention:
            attention[question.attention] += 1
    blocked = blocked_new(gates)
    return {
        "by_status": _pairs(session, "SELECT status, COUNT(*) FROM questions WHERE node_id IS NOT NULL GROUP BY status"),
        "active_nodes_without_question": _scalar(session, "SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND NOT EXISTS "
                                                          "(SELECT 1 FROM questions q WHERE q.node_id=n.id AND q.status='active')"),
        "retired_nodes": _scalar(session, "SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND NOT EXISTS "
                                          "(SELECT 1 FROM questions q WHERE q.node_id=n.id AND q.status='active') AND EXISTS "
                                          "(SELECT 1 FROM questions q WHERE q.node_id=n.id AND q.status='retired')"),
        "stuck_pending": len([q for q in waiting_questions(session) if q.node_id is not None]),
        "new": sum(1 for g in gates.values() if g.is_new),
        "blocked_new": len(blocked),
        "unlocked": sum(1 for g in gates.values() if g.unlocked_at is not None),
        "with_prerequisites": sum(1 for g in gates.values() if g.prerequisites),
        "attention": dict(attention),
    }


def _tokens(session) -> dict:
    since = session.execute(text("SELECT MIN(created_at) FROM nodes")).scalar()
    if since is None:
        return {"since": None, "by_kind": [], "by_source": [], "total": {"calls": 0, "tokens_in": 0, "tokens_out": 0, "seconds": 0}}
    marks = ",".join(f":k{i}" for i in range(len(GRAPH_JOB_KINDS)))
    params = {**{f"k{i}": kind for i, kind in enumerate(GRAPH_JOB_KINDS)}, "since": since}
    by_kind = [{"kind": kind, "calls": calls, "tokens_in": tin or 0, "tokens_out": tout or 0, "seconds": int(ms or 0) // 1000}
               for kind, calls, tin, tout, ms in session.execute(text(
                   f"SELECT kind, COUNT(*), SUM(tokens_in), SUM(tokens_out), SUM(duration_ms) FROM generation_runs "
                   f"WHERE kind IN ({marks}) AND finished_at >= :since GROUP BY kind"), params)]
    by_kind.sort(key=lambda row: -row["tokens_in"])
    by_source = [{"course": course, "source": source, "calls": calls, "tokens_in": tin or 0, "tokens_out": tout or 0}
                 for course, source, calls, tin, tout in session.execute(text(
                     f"SELECT COALESCE(c.slug,'—'), COALESCE(d.relative_path,'(trabajos sin fragmento)'), COUNT(*), "
                     f"SUM(r.tokens_in), SUM(r.tokens_out) FROM generation_runs r JOIN jobs j ON j.id=r.job_id "
                     f"LEFT JOIN document_chunks ch ON ch.id=j.chunk_id LEFT JOIN documents d ON d.id=ch.document_id "
                     f"LEFT JOIN courses c ON c.id=COALESCE(d.course_id, j.course_id) "
                     f"WHERE r.kind IN ({marks}) AND r.finished_at >= :since GROUP BY 1, 2 ORDER BY SUM(r.tokens_in) DESC"), params)]
    total = {key: sum(row[key] for row in by_kind) for key in ("calls", "tokens_in", "tokens_out", "seconds")}
    return {"since": str(since), "by_kind": by_kind, "by_source": by_source, "total": total}


## @brief Métricas de forma, procedencia, bloqueo, preguntas y coste del grafo, solo con SQL.
# @param session Sesión de solo lectura.
# @return Diccionario serializable en JSON; los cocientes son `None` si no hay denominador. El coste cuenta los trabajos del grafo
# terminados desde que existe el primer nodo (`tokens.since`): verify_questions y fix_question incluyen las preguntas de nodo.
def graph_stats(session) -> dict:
    by_status = _pairs(session, "SELECT status, COUNT(*) FROM nodes GROUP BY status")
    active = by_status.get("active", 0)
    provenance = _pairs(session, "SELECT provenance, COUNT(*) FROM nodes WHERE status='active' GROUP BY provenance")
    semantic = _pairs(session, "SELECT COALESCE(semantic_type,'—'), COUNT(*) FROM nodes WHERE status='active' GROUP BY 1")
    single = _scalar(session, "SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND "
                              "(SELECT COUNT(*) FROM node_evidence e WHERE e.node_id=n.id AND e.retired_at IS NULL) <= 1")
    stubs = [row[0] for row in session.execute(text("SELECT json_extract(draft,'$.adoption') FROM nodes WHERE status='stub'"))]
    open_jobs: dict[str, dict[str, int]] = defaultdict(dict)
    # verify_questions y fix_question también existen fuera del grafo: solo cuentan los creados desde el primer concepto.
    since = session.execute(text("SELECT MIN(created_at) FROM nodes")).scalar()
    kinds = GRAPH_JOB_KINDS if since is not None else GRAPH_JOB_KINDS[:6]
    marks = ",".join(f":k{i}" for i in range(len(kinds)))
    for kind, status, count in session.execute(text(
            f"SELECT type, status, COUNT(*) FROM jobs WHERE type IN ({marks}) AND status IN ('pending','claimed','failed') "
            f"AND created_at >= COALESCE(:since, created_at) GROUP BY type, status"),
            {**{f"k{i}": kind for i, kind in enumerate(kinds)}, "since": since}):
        open_jobs[kind][status] = count
    return {
        "nodes": {"by_status": by_status, "active": active,
                  "stubs_pending": sum(1 for adoption in stubs if adoption in (None, "pending", "queued", "verifying")),
                  "stubs_by_adoption": {str(k or "—"): stubs.count(k) for k in set(stubs)}},
        "provenance": {"counts": provenance, "attention_ratio": _ratio(provenance.get("inferred", 0) + provenance.get("external", 0), active)},
        "semantic_types": {"counts": semantic, "fact_ratio": _ratio(semantic.get("fact", 0), active)},
        "judge": {"verdicts": _pairs(session, "SELECT v.value, COUNT(*) FROM nodes n, json_each(n.draft, '$.verdicts') v "
                                              "WHERE json_type(n.draft, '$.verdicts')='object' GROUP BY v.value")},
        "discarded": {"duplicates_by_reason": _pairs(session, "SELECT reject_reason, COUNT(*) FROM nodes WHERE status='duplicate' GROUP BY 1"),
                      "rejected_by_reason": _pairs(session, "SELECT reject_reason, COUNT(*) FROM nodes WHERE status='rejected' GROUP BY 1")},
        "shape": _shape(session),
        "sources": {"single": single, "multi": active - single},
        "edges": {"by_type": _pairs(session, "SELECT type, COUNT(*) FROM node_edges GROUP BY type"),
                  "requires_from_link_parents": _scalar(session, "SELECT COUNT(*) FROM node_edges e JOIN generation_runs r ON r.id=e.run_id "
                                                                 "WHERE e.type='requires' AND r.kind='link_parents'")},
        "questions": _questions(session),
        "jobs_open": {kind: statuses for kind, statuses in open_jobs.items()},
        "tokens": _tokens(session),
    }
