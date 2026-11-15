"""Consolidación de padres (`link_parents`): decide de qué concepto depende cada nodo que quedó sin padre.

El extractor solo nombra un padre si declara `subjects` o `requires`; los nodos que salen con ambos vacíos no tenían quién les
creara el stub que la adopción rellena. Esta fase se ejecuta cuando ya no quedan trabajos de nodos en curso:

    nodos activos sin `requires` entrante y que no son `definition`
      → recuperación híbrida (vectores + BM25 + encabezado): candidatos a padre y chunks que lo definen
      → link_parents (LLM, un trabajo por sección y lote): padre existente, padre nuevo (con su chunk) o raíz
      → aristas `requires` (con comprobación de ciclos) y stubs con su chunk definidor → adopt_stub (nodos.py).

Un padre nuevo nunca se inventa en el Core: es un stub cuya sección es el chunk que eligió el LLM, y la adopción comprueba que
su cita figure en ese chunk y verifica el resultado como el de cualquier otro nodo.
"""

from sqlalchemy import select

from ..models import DocumentChunk, Job, Node, NodeEdge
from . import nodes as graph
from . import retrieval

_ACTIVE_JOBS = ["pending", "claimed"]


def pending_link_ids(session, exclude_job_id: int | None = None) -> set[str]:
    found: set[str] = set()
    for job in session.scalars(select(Job).where(Job.type == "link_parents", Job.invalidated_at.is_(None),
                                                 Job.status.in_(_ACTIVE_JOBS), Job.id != (exclude_job_id or 0))):
        found.update(item["id"] for item in job.payload.get("nodes", []))
    return found


def eligible_nodes(session, exclude_job_id: int | None = None) -> list[Node]:
    """Nodos activos con texto, sin padre, que no definen una entidad y que aún no se han consolidado."""
    busy = pending_link_ids(session, exclude_job_id)
    has_parent = select(NodeEdge.child_id).where(NodeEdge.type == "requires")
    rows = session.scalars(select(Node).where(
        Node.status == "active", Node.provenance == "text", Node.claim.is_not(None), Node.chunk_id.is_not(None),
        Node.semantic_type != "definition", Node.id.not_in(has_parent)).order_by(Node.created_at, Node.id))
    return [n for n in rows if n.id not in busy and (n.draft or {}).get("parents") not in ("linked", "root")]


def descendants(session, node_id: str) -> set[str]:
    seen, frontier = set(), [node_id]
    while frontier:
        found = session.scalars(select(NodeEdge.child_id).where(NodeEdge.parent_id.in_(frontier), NodeEdge.type == "requires")).all()
        frontier = [c for c in found if c not in seen]
        seen.update(frontier)
    return seen


def _excerpt(chunk, size: int) -> str:
    body = chunk.content.strip()
    if body.startswith("#"):  # el encabezado ya va en heading_path
        body = body.split("\n", 1)[1].strip() if "\n" in body else ""
    return " ".join(body.split())[:size]


def candidates_for(session, node: Node, pool: list[Node], settings) -> dict:
    """Candidatos a padre de un nodo: nodos del curso y chunks de su documento, por recuperación híbrida."""
    vector = graph.node_vector(session, node.id)
    query = f"{node.name}: {node.claim}"
    blocked = descendants(session, node.id) | {node.id}
    nodes = retrieval.rank_nodes(session, [n for n in pool if n.id not in blocked], query, vector, settings.link_candidates_nodes)
    origin = session.get(DocumentChunk, node.chunk_id)
    chunks = [c for c in origin.document.chunks if c.retired_at is None]
    ranked = retrieval.rank_chunks(session, chunks, query, vector, settings.link_candidates_chunks)
    return {"nodes": nodes, "chunks": ranked}


def enqueue_link_parents(session, settings) -> list[int]:
    """Encola un trabajo por sección (chunk.parent_path) y lote con los nodos que necesitan padre."""
    eligible = eligible_nodes(session)
    if not eligible:
        return []
    pools: dict[int | None, list[Node]] = {}
    groups: dict[tuple, list[Node]] = {}
    for node in eligible:
        chunk = session.get(DocumentChunk, node.chunk_id)
        groups.setdefault((node.course_id, chunk.document_id, chunk.parent_path), []).append(node)
        if node.course_id not in pools:
            pools[node.course_id] = list(session.scalars(select(Node).where(
                Node.status == "active", Node.course_id == node.course_id, Node.claim.is_not(None))))
    jobs = []
    for (course_id, _document, section), group in groups.items():
        for start in range(0, len(group), settings.link_parents_batch):
            batch = group[start:start + settings.link_parents_batch]
            node_catalog, chunk_catalog, items = {}, {}, []
            for node in batch:
                found = candidates_for(session, node, pools[node.course_id], settings)
                for other in found["nodes"]:
                    node_catalog[other.id] = {"name": other.name, "semantic_type": other.semantic_type,
                                              "claim": (other.claim or "")[:settings.link_excerpt_chars]}
                for chunk in found["chunks"]:
                    chunk_catalog[str(chunk.id)] = {"heading_path": chunk.heading_path,
                                                    "excerpt": _excerpt(chunk, settings.link_excerpt_chars)}
                items.append({"id": node.id, "name": node.name, "claim": node.claim, "semantic_type": node.semantic_type,
                              "heading_path": session.get(DocumentChunk, node.chunk_id).heading_path,
                              "candidate_nodes": [o.id for o in found["nodes"]],
                              "candidate_chunks": [c.id for c in found["chunks"]]})
            first = session.get(DocumentChunk, batch[0].chunk_id)
            job = Job(type="link_parents", profile="generate", course_id=course_id, chunk_id=first.id,
                      priority=settings.priority_judge,
                      payload={"nodes": items, "nodes_catalog": node_catalog, "chunks_catalog": chunk_catalog,
                               "section": section, "language": first.document.language})
            session.add(job)
            session.flush()
            jobs.append(job.id)
    return jobs


def maybe_consolidate(session, settings, exclude_job_id: int | None = None) -> dict:
    """Cuando ya no quedan trabajos de nodos en curso: primero consolida padres y, cuando no queda nada por consolidar, adopta stubs."""
    busy = session.scalar(select(Job.id).where(
        Job.type.in_(("extract_nodes", "judge_nodes", "verify_nodes", "link_parents")), Job.status.in_(_ACTIVE_JOBS),
        Job.id != (exclude_job_id or 0)).limit(1))
    if busy is not None or session.scalar(select(Node.id).where(Node.status == "candidate").limit(1)) is not None:
        return {"adopt_jobs": []}
    if settings.graph_link_parents:
        link_jobs = enqueue_link_parents(session, settings)
        if link_jobs:
            return {"link_jobs": link_jobs, "adopt_jobs": []}
    return {"adopt_jobs": graph.maybe_adopt(session, settings, exclude_job_id)}


def process_link_parents(session, job, output, settings, embedder, run):
    from .results import ResultConflictError
    index = graph.EntityIndex(session)
    by_id = {item["id"]: item for item in job.payload["nodes"]}
    linked, roots, new_parents, refused, skipped = [], [], [], [], []
    for item in output["items"]:
        node = session.get(Node, item["id"])
        if node is None or node.status != "active":
            skipped.append(item["id"])
            continue
        allowed_nodes, allowed_chunks = set(by_id[node.id]["candidate_nodes"]), set(by_id[node.id]["candidate_chunks"])
        made = 0
        for ref in item["parents"] if item["decision"] == "link" else []:
            if ref.get("node_id"):
                parent = session.get(Node, ref["node_id"]) if ref["node_id"] in allowed_nodes else None
                if parent is None or parent.status not in ("active", "stub"):
                    refused.append(ref["node_id"])
                    continue
            else:
                name = (ref.get("new_name") or "").strip()
                if not name or graph.entity_key(name) == graph.entity_key(node.name):
                    refused.append(name)
                    continue
                parent = index.find(name, exclude=node.id)
                chunk_id = ref.get("chunk_id") if ref.get("chunk_id") in allowed_chunks else None
                if parent is None:
                    parent = graph._resolve_entity(session, index, name, node, run.id)
                    new_parents.append(parent.id)
                if parent.status == "stub" and chunk_id and not (parent.draft or {}).get("section_chunk_id"):
                    parent.draft = {**(parent.draft or {}), "section_chunk_id": chunk_id}  # la adopción parte de este chunk
            if graph.would_cycle(session, parent.id, node.id) or not graph.add_edge(session, parent.id, node.id, "requires", run.id):
                refused.append(parent.id)  # ciclo o arista repetida: el DAG no admite la nueva arista
                continue
            made += 1
        node.draft = {**(node.draft or {}), "parents": "linked" if made else "root"}
        (linked if made else roots).append(node.id)
    session.flush()
    if not linked and not roots and skipped:
        raise ResultConflictError("los nodos ya no necesitan padre")
    return {"linked": linked, "roots": roots, "new_parents": new_parents, "refused": refused, "skipped": skipped,
            **maybe_consolidate(session, settings, job.id)}
