## @file nodes.py
# @brief Grafo de conocimiento: extracción, duplicados, verificación, stubs, adopción y preguntas por nodo.

"""Pipeline del grafo de conocimiento (docs/GRAFO.md).

Orden de coste creciente (cada paso descarta candidatos antes de que el siguiente gaste tokens):

    extract_nodes (LLM) → duplicado exacto y comprobaciones mecánicas (sin LLM)
    → embeddings + juez solo por encima del umbral T (judge_nodes) → verify_nodes (LLM)
    → aplicar aristas, sujetos y stubs → adopt_stub (LLM) → node_question (LLM) → verify_questions.

El estado intermedio de un candidato vive en `Node.draft["stage"]`: new → judging → verifying → done.
Las aristas no se aplican hasta que el nodo se verifica: un nodo alucinado no puede crear relaciones.
"""

import re
import unicodedata

from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..models import (DocumentChunk, Job, Node, NodeAlias, NodeEdge, NodeEvidence, NodeSubject, Question, Verification,
                      utcnow)

SEMANTIC_TO_KIND = {"definition": "concept", "property": "concept", "procedure": "procedure",
                    "comparison": "relation", "formula": "application", "fact": "concept"}
_ARTICLES = frozenset(("el", "la", "los", "las", "un", "una", "o", "a", "os", "as", "the"))
# Palabras que acaban en «s» sin ser plural, y plurales en «-ces» de singular en «-z» (el resto de «-ces» viene de «-ce»).
_INVARIANT = frozenset(("lunes", "martes", "miercoles", "jueves", "viernes", "menos", "pues", "paris"))
_IRREGULAR = {"matrices": "matriz", "raices": "raiz", "veces": "vez", "cruces": "cruz", "luces": "luz", "voces": "voz",
              "peces": "pez", "lapices": "lapiz", "directrices": "directriz"}


# ---------------------------------------------------------------------------------------------------------------------
# Normalización
# ---------------------------------------------------------------------------------------------------------------------

def norm(value: str) -> str:
    """Normalización de duplicado exacto: NFKC, minúsculas y espacios colapsados."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value or "")).strip().lower()


def _singular(token: str) -> str:
    """Raíz de plural de un token (castellano y gallego): quita «-s» y después la «-e» final, de modo que singular y plural
    coinciden tanto si el singular acaba en vocal («sistemas»/«sistema») como en consonante («redes»/«red») o en «-e»
    («agentes»/«agente»). Es una clave, no una palabra: solo importa que ambas formas den el mismo resultado.
    Solo toca palabras (≥ 4 letras): las siglas y los símbolos («DES», «A*», «C++») quedan como están."""
    if len(token) < 4 or not (token.isascii() and token.isalpha()):
        return token
    if token in _IRREGULAR:
        return _IRREGULAR[token]
    if token in _INVARIANT:
        return token
    if len(token) >= 6 and token.endswith(("ais", "eis", "ois", "uis")):
        return token[:-2] + "l"  # gallego: animais → animal, papeis → papel
    if token.endswith("s") and not token.endswith(("sis", "us", "ss")):  # análisis, virus, class: no son plurales
        token = token[:-1]
    if len(token) >= 4 and token.endswith("e"):
        token = token[:-1]
    return token


def entity_key(value: str) -> str:
    """Clave de nombre de entidad: sin tildes, signos, artículos iniciales ni plural («El perceptrón» = «perceptron»,
    «Sistemas expertos» = «Sistema experto»)."""
    plain = unicodedata.normalize("NFKD", norm(value))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    tokens = re.findall(r"[\w*+#.\-]+", plain)
    while len(tokens) > 1 and tokens[0] in _ARTICLES:
        tokens.pop(0)
    return " ".join(_singular(t) for t in tokens)


def squash(value: str) -> str:
    """Normalización de la comprobación de citas: sin énfasis Markdown, espacios colapsados y minúsculas."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", re.sub(r"[*_`]", "", value or ""))).strip().lower()


def quote_in(quote: str, content: str) -> bool:
    return bool(quote and quote.strip()) and squash(quote) in squash(content)


def embed_text(node: Node) -> str:
    return f"{node.name}: {node.claim}" if node.claim else node.name


# ---------------------------------------------------------------------------------------------------------------------
# Índice de entidades (nombre exacto y alias)
# ---------------------------------------------------------------------------------------------------------------------

class EntityIndex:
    """Resuelve un nombre a un nodo por clave de entidad exacta o alias (sin LLM ni embeddings).

    Solo contiene nodos `active` y `stub`: un candidato aún sin verificar puede acabar `rejected`, y una arista hacia él
    quedaría colgando. Si el concepto no existe todavía se crea un stub, que rellena después el nodo que lo defina
    (`_fill_stub`). Los candidatos de la propia verificación en curso se añaden con `add` justo antes de aplicarlos.
    """

    RESOLVABLE = ("active", "stub")

    def __init__(self, session):
        self.session = session
        self.by_key: dict[str, Node] = {}
        rows = session.scalars(select(Node).where(Node.status.in_(self.RESOLVABLE)).order_by(Node.created_at, Node.id))
        for node in rows:
            self.add(node)
        for alias in session.scalars(select(NodeAlias)):
            node = session.get(Node, alias.node_id)
            if node is not None and node.status in self.RESOLVABLE:
                self.by_key.setdefault(entity_key(alias.alias), node)

    def add(self, node: Node) -> None:
        priority = {"active": 0, "stub": 1, "candidate": 2}
        key = entity_key(node.name)
        current = self.by_key.get(key)
        if current is None or priority[node.status] < priority[current.status]:
            self.by_key[key] = node

    def find(self, name: str, exclude: str | None = None) -> Node | None:
        node = self.by_key.get(entity_key(name))
        return node if node is not None and node.id != exclude else None


# ---------------------------------------------------------------------------------------------------------------------
# Aristas
# ---------------------------------------------------------------------------------------------------------------------

def would_cycle(session, parent_id: str, child_id: str) -> bool:
    """True si añadir parent→child cierra un ciclo: el padre ya depende, directa o indirectamente, del hijo."""
    session.flush()
    seen, frontier = set(), [child_id]
    while frontier:
        current = frontier.pop()
        if current == parent_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        frontier.extend(session.scalars(select(NodeEdge.child_id).where(NodeEdge.parent_id == current,
                                                                      NodeEdge.type == "requires")))
    return False


def add_edge(session, parent_id: str, child_id: str, kind: str, run_id: int | None) -> bool:
    """Crea la arista si no existe y, en `requires`, si no cierra un ciclo. related/contradicts son simétricas."""
    if parent_id == child_id:
        return False
    if kind in ("related", "contradicts"):
        parent_id, child_id = sorted((parent_id, child_id))
    if session.get(NodeEdge, (parent_id, child_id, kind)) is not None:
        return False
    if kind == "requires" and would_cycle(session, parent_id, child_id):
        return False
    # INSERT ... ON CONFLICT DO NOTHING: dos trabajos paralelos (transacciones distintas) pueden crear la misma
    # arista y el `get` de arriba no ve la escritura sin confirmar del otro. Esto además vuelca la sesión,
    # así que una arista nueva ya es visible para la comprobación del siguiente intento.
    created = session.execute(sqlite_insert(NodeEdge).values(
        parent_id=parent_id, child_id=child_id, type=kind, run_id=run_id, created_at=utcnow()
    ).on_conflict_do_nothing()).rowcount
    if created == 1:
        from .prerequisites import mark_dirty
        mark_dirty(session)  # SQL directo: el ORM no ve la arista nueva
    return created == 1


# ---------------------------------------------------------------------------------------------------------------------
# Vectores y vecinos
# ---------------------------------------------------------------------------------------------------------------------

def insert_node_vector(session, node_id: str, embedding) -> None:
    session.execute(text("DELETE FROM vec_nodes WHERE node_id=:id"), {"id": node_id})
    session.execute(text("INSERT INTO vec_nodes (node_id, embedding) VALUES (:id, :vec)"),
                    {"id": node_id, "vec": str(embedding)})


def node_vector(session, node_id: str):
    return session.execute(text("SELECT embedding FROM vec_nodes WHERE node_id=:id LIMIT 1"), {"id": node_id}).scalar()


def similarity(session, a: str, b: str) -> float | None:
    vector = node_vector(session, a)
    if vector is None:
        return None
    row = session.execute(text("SELECT vec_distance_cosine(embedding, :vec) FROM vec_nodes WHERE node_id=:id"),
                          {"vec": vector, "id": b}).scalar()
    return None if row is None else 1.0 - row


def find_neighbors(session, node: Node, settings) -> list[dict]:
    """Nodos anteriores (activos o candidatos de otra ejecución) cuyo claim supera el umbral T, con tope k."""
    vector = node_vector(session, node.id)
    if vector is None:
        return []
    rows = session.execute(text(
        "SELECT v.node_id, vec_distance_cosine(v.embedding, :vec) AS distance FROM vec_nodes v "
        "JOIN nodes x ON x.id=v.node_id WHERE x.status IN ('active','candidate') AND v.node_id<>:me "
        "AND (x.run_id IS NULL OR :run IS NULL OR x.run_id<>:run) AND x.created_at<=:created "
        "ORDER BY distance, x.id LIMIT 50"),
        {"vec": vector, "me": node.id, "run": node.run_id, "created": node.created_at}).fetchall()
    found = {row[0]: 1.0 - row[1] for row in rows if 1.0 - row[1] >= settings.node_judge_threshold}
    for other_id in (node.draft or {}).get("same_name", []):  # mismo nombre: siempre al juez
        other = session.get(Node, other_id)
        if other_id != node.id and other is not None and other.status in ("active", "candidate") and other_id not in found:
            sim = similarity(session, node.id, other_id)
            found[other_id] = sim if sim is not None else 0.0
    ordered = sorted(found.items(), key=lambda item: (-item[1], item[0]))[:settings.node_judge_max_candidates]
    return [{"id": other_id, "name": session.get(Node, other_id).name, "claim": session.get(Node, other_id).claim,
             "semantic_type": session.get(Node, other_id).semantic_type, "similarity": round(sim, 4)}
            for other_id, sim in ordered]


# ---------------------------------------------------------------------------------------------------------------------
# Trabajos
# ---------------------------------------------------------------------------------------------------------------------

def neighbor_context(document, chunk, settings) -> dict:
    """Cola del fragmento anterior y cabeza del siguiente (mismo apartado): contexto, nunca fuente de nodos."""
    size = settings.generation_neighbor_chars
    current = sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (c.ordinal, c.id))
    position = next((i for i, c in enumerate(current) if c.id == chunk.id), None)
    if not size or position is None:
        return {"background_before": "", "background_after": ""}
    before = current[position - 1] if position else None
    after = current[position + 1] if position + 1 < len(current) else None
    return {"background_before": before.content[-size:] if before and before.parent_path == chunk.parent_path else "",
            "background_after": after.content[:size] if after and after.parent_path == chunk.parent_path else ""}


def extraction_payload(document, chunk, settings) -> dict:
    return {"heading_path": chunk.heading_path, "content": chunk.content, "language": document.language,
            "part": chunk.part, "parts": chunk.parts, "max_nodes": settings.node_max_per_chunk,
            **neighbor_context(document, chunk, settings)}


def enqueue_extraction(session, chunk: DocumentChunk, settings, force: bool = False) -> int | None:
    """Encola la extracción de un chunk; idempotente salvo `force`. Devuelve el id del trabajo o None si se omite."""
    pending = session.scalar(select(Job.id).where(Job.type == "extract_nodes", Job.chunk_id == chunk.id,
                                                  Job.invalidated_at.is_(None), Job.status.in_(["pending", "claimed"])).limit(1))
    if pending is not None:
        return None
    if not force and session.scalar(select(Job.id).where(Job.type == "extract_nodes", Job.chunk_id == chunk.id,
                                                         Job.status == "done").limit(1)):
        return None
    job = Job(type="extract_nodes", profile="generate", course_id=chunk.document.course_id, chunk_id=chunk.id,
              priority=settings.priority_bulk, payload=extraction_payload(chunk.document, chunk, settings))
    session.add(job)
    session.flush()
    return job.id


def enqueue_course_extraction(session, course_id: int, settings, limit: int | None = None, force: bool = False,
                              heading: str | None = None) -> list[int]:
    from ..models import Document
    chunks = session.scalars(select(DocumentChunk).join(Document, Document.id == DocumentChunk.document_id).where(
        Document.course_id == course_id, Document.deleted_at.is_(None), DocumentChunk.retired_at.is_(None))
        .order_by(Document.id, DocumentChunk.ordinal))
    jobs = []
    for chunk in chunks:
        if limit is not None and len(jobs) >= limit:
            break
        if heading and heading.lower() not in chunk.heading_path.lower():
            continue
        job_id = enqueue_extraction(session, chunk, settings, force)
        if job_id is not None:
            jobs.append(job_id)
    return jobs


def fragment_of(chunk, settings) -> dict:
    return {"chunk_id": chunk.id, "heading_path": chunk.heading_path, "content": chunk.content,
            "language": chunk.document.language, **neighbor_context(chunk.document, chunk, settings)}


def verify_item(session, node: Node) -> dict:
    """Entrada de verificación de un nodo, o de la propuesta de adopción guardada en su draft."""
    proposal = (node.draft or {}).get("adopted") or {}
    evidence = proposal.get("evidence") or [{"kind": e.kind, "quote": e.quote} for e in node.evidence if e.retired_at is None]
    if proposal.get("provenance") in ("inferred", "external"):
        evidence = [{"kind": "child", "claim": c["claim"], "quote": c["quote"]} for c in proposal.get("children", [])]
    return {"id": node.id, "name": node.name, "claim": proposal.get("claim", node.claim),
            "semantic_type": proposal.get("semantic_type", node.semantic_type),
            "provenance": proposal.get("provenance", node.provenance), "evidence": evidence}


def verification_chunk_id(node: Node) -> int | None:
    """Fragmento contra el que se verifica un nodo. Un padre adoptado por inferencia o por conocimiento general no lo tiene:
    su evidencia son los claims de sus hijos, así que todos los de un lote van en un único trabajo."""
    proposal = (node.draft or {}).get("adopted") or {}
    if proposal.get("provenance") in ("inferred", "external"):
        return None
    return proposal.get("chunk_id", node.chunk_id)


def enqueue_node_verification(session, nodes: list[Node], settings) -> list[int]:
    """Un trabajo verify_nodes por fragmento; los nodos sin fragmento (adopción inferida o externa) van juntos."""
    groups: dict[int | None, list[Node]] = {}
    for node in nodes:
        groups.setdefault(verification_chunk_id(node), []).append(node)
    jobs = []
    for chunk_id, group in groups.items():
        chunk = session.get(DocumentChunk, chunk_id) if chunk_id else None
        job = Job(type="verify_nodes", profile="verify", course_id=group[0].course_id, chunk_id=chunk_id,
                  priority=settings.priority_judge,
                  payload={"fragment": fragment_of(chunk, settings) if chunk is not None else None,
                           "nodes": [verify_item(session, n) for n in group]})
        session.add(job)
        session.flush()
        jobs.append(job.id)
    return jobs


def enqueue_judgement(session, items: list[dict], course_id, settings) -> int | None:
    if not items:
        return None
    job = Job(type="judge_nodes", profile="verify", course_id=course_id, priority=settings.priority_judge,
              payload={"items": items})
    session.add(job)
    session.flush()
    return job.id


def advance_candidates(session, settings, embedder) -> dict:
    """Vectoriza los candidatos nuevos, busca vecinos y encola juez o verificación. Idempotente y reintentable."""
    new = [n for n in session.scalars(select(Node).where(Node.status == "candidate").order_by(Node.created_at, Node.id))
           if (n.draft or {}).get("stage") == "new"]
    if not new:
        return {}
    missing = [n for n in new if n.embedded_at is None]
    if missing:
        vectors = embedder.embed([embed_text(n) for n in missing])
        if vectors is None:
            return {"pending_embeddings": len(missing)}
        for node, vector in zip(missing, vectors):
            insert_node_vector(session, node.id, vector)
            node.embedded_at = utcnow()
        session.flush()
    judge, verify = [], []
    for node in new:
        neighbors = find_neighbors(session, node, settings)
        if neighbors:
            node.draft = {**node.draft, "stage": "judging"}
            judge.append({"id": node.id, "candidate": {"name": node.name, "claim": node.claim,
                          "semantic_type": node.semantic_type, "subjects": [s.name for s in node.subjects]},
                          "neighbors": neighbors})
        else:
            node.draft = {**node.draft, "stage": "verifying"}
            verify.append(node)
    by_course: dict[int | None, list[dict]] = {}
    for item in judge:
        by_course.setdefault(session.get(Node, item["id"]).course_id, []).append(item)
    judge_jobs = [enqueue_judgement(session, items, course, settings) for course, items in by_course.items()]
    return {"judge_jobs": judge_jobs, "verify_jobs": enqueue_node_verification(session, verify, settings)}


# ---------------------------------------------------------------------------------------------------------------------
# Resultados
# ---------------------------------------------------------------------------------------------------------------------

def _validation_error():
    from .results import ResultValidationError
    return ResultValidationError


def process_extract_nodes(session, job, output, settings, embedder, run):
    from .results import ResultValidationError
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    if job.invalidated_at is not None or job.payload.get("content") != chunk.content:
        raise ResultValidationError("versión del origen del trabajo ya no es vigente")
    index = {norm(n.claim): n for n in session.scalars(select(Node).where(Node.status.in_(("active", "candidate", "stub")),
                                                                         Node.claim.is_not(None)))}
    names = {}
    for node in session.scalars(select(Node).where(Node.status.in_(("active", "candidate")))):
        names.setdefault(entity_key(node.name), []).append(node.id)
    created, duplicates, rejected = [], [], []
    for item in output["nodes"]:
        name, claim, quote = item["name"].strip(), item["claim"].strip(), item["quote"].strip()
        base = dict(name=name, claim=claim, semantic_type=item["semantic_type"], run_id=run.id,
                    course_id=job.course_id, chunk_id=chunk.id)
        if not quote_in(quote, chunk.content):
            node = Node(**base, status="rejected", reject_reason="quote_not_in_source",
                        draft={"quote": quote})
            session.add(node)
            rejected.append(node)
            continue
        same_claim = index.get(norm(claim))
        if same_claim is not None:
            node = Node(**base, status="duplicate", duplicate_of=same_claim.id, reject_reason="exact")
            session.add(node)
            session.flush()
            _learn_from_duplicate(session, node, same_claim, quote, chunk, run.id)
            duplicates.append(node)
            continue
        node = Node(**base, status="candidate", provenance="text",
                    draft={"stage": "new", "requires": [r.strip() for r in item["requires"] if r.strip()],
                           "same_name": list(names.get(entity_key(name), []))})  # copia: `names` se amplía después
        session.add(node)
        session.flush()
        session.add(NodeEvidence(node_id=node.id, chunk_id=chunk.id, quote=quote, kind="text", run_id=run.id,
                                 locator=chunk.heading_path))
        for subject in dict.fromkeys(s.strip() for s in item["subjects"] if s.strip()):
            if entity_key(subject) == entity_key(name):
                continue  # un nodo no es sujeto de sí mismo: crearía un stub homónimo que se adoptaría como su padre
            session.add(NodeSubject(node_id=node.id, name=subject))
        index[norm(claim)] = node
        names.setdefault(entity_key(name), []).append(node.id)
        created.append(node)
    session.flush()
    advance = advance_candidates(session, settings, embedder)
    return {"created": [n.id for n in created], "duplicates": [n.id for n in duplicates],
            "rejected": [n.id for n in rejected], "skipped_reason": output.get("skipped_reason"), **advance}


def _learn_from_duplicate(session, duplicate: Node, kept: Node, quote: str | None, chunk, run_id) -> None:
    """El nodo nuevo se descarta, pero su nombre se aprende como alias y su cita como evidencia del existente."""
    if entity_key(duplicate.name) != entity_key(kept.name) and not any(
            entity_key(a.alias) == entity_key(duplicate.name) for a in kept.aliases):
        session.add(NodeAlias(node_id=kept.id, alias=duplicate.name, origin="learned"))
    if quote and chunk is not None and not any(e.chunk_id == chunk.id and e.quote == quote for e in kept.evidence):
        session.add(NodeEvidence(node_id=kept.id, chunk_id=chunk.id, quote=quote, kind="text", run_id=run_id,
                                 locator=chunk.heading_path))
    if kept.provenance != "text" and quote:
        kept.provenance = "text"  # evidencia textual nueva: el padre adoptivo pierde la etiqueta


def process_judge_nodes(session, job, output, settings, embedder, run):
    from .results import ResultConflictError
    payload = {item["id"]: item for item in job.payload["items"]}
    nodes = {nid: session.get(Node, nid) for nid in payload}
    if any(n is None or n.status != "candidate" or (n.draft or {}).get("stage") != "judging" for n in nodes.values()):
        raise ResultConflictError("los candidatos ya no esperan este juicio")
    verify, outcomes = [], {}
    for item in output["items"]:
        node = nodes[item["id"]]
        verdicts = {v["neighbor_id"]: v["v"] for v in item["verdicts"]}
        outcomes[node.id] = verdicts
        same = next((nid for nid, v in verdicts.items() if v == "same"), None)
        if same is not None:
            kept = session.get(Node, same)
            node.status, node.duplicate_of, node.reject_reason = "duplicate", kept.id, "judge"
            node.draft = {**node.draft, "stage": "done", "verdicts": verdicts}
            quote = next((e.quote for e in node.evidence), None)
            chunk = session.get(DocumentChunk, node.chunk_id) if node.chunk_id else None
            _learn_from_duplicate(session, node, kept, quote, chunk, run.id)
            continue
        edges = []
        for neighbor_id, v in verdicts.items():
            edges.append({"type": {"distinct": "related", "detail_of": "requires", "parent_of": "requires",
                                   "contradicts": "contradicts"}[v], "other": neighbor_id, "verdict": v})
        node.draft = {**node.draft, "stage": "verifying", "edges": edges, "verdicts": verdicts}
        verify.append(node)
    session.flush()
    verify_jobs = enqueue_node_verification(session, verify, settings)
    return {"judged": outcomes, "verify_jobs": verify_jobs, **_consolidate(session, settings, job.id)}


def _resolve_entity(session, index: EntityIndex, name: str, origin: Node, run_id) -> Node:
    """Resuelve un nombre a un nodo existente o crea un stub que sostenga las aristas hasta su adopción."""
    found = index.find(name, exclude=origin.id)
    if found is not None:
        return found
    stub = Node(name=name.strip(), status="stub", provenance="text", course_id=origin.course_id, run_id=run_id,
                draft={"adoption": "pending"})
    session.add(stub)
    session.flush()
    index.add(stub)
    return stub


def _fill_stub(session, stub: Node, node: Node) -> Node:
    """Un nodo que define la entidad rellena el stub existente en lugar de crear otro nodo."""
    if entity_key(node.name) != entity_key(stub.name):
        session.add(NodeAlias(node_id=stub.id, alias=node.name, origin="learned"))
    stub.claim, stub.semantic_type, stub.status = node.claim, node.semantic_type, "active"
    stub.provenance, stub.run_id, stub.chunk_id, stub.course_id = "text", node.run_id, node.chunk_id, node.course_id
    stub.embedded_at = node.embedded_at
    stub.draft = {"stage": "done", "filled_from": node.id}
    for evidence in list(node.evidence):
        evidence.node_id = stub.id
    session.flush()
    session.execute(text("INSERT INTO vec_nodes (node_id, embedding) SELECT :new, embedding FROM vec_nodes WHERE node_id=:old"),
                    {"new": stub.id, "old": node.id})
    session.execute(text("DELETE FROM vec_nodes WHERE node_id=:old"), {"old": node.id})
    node.status, node.duplicate_of, node.reject_reason = "duplicate", stub.id, "filled_stub"
    node.draft = {"stage": "done"}
    return stub


def activate_node(session, node: Node, index: EntityIndex, settings, run_id) -> Node:
    """Aplica un nodo verificado: rellena un stub o pasa a active, y después aristas, sujetos y juicio."""
    draft = node.draft or {}
    target = node
    stub = index.find(node.name, exclude=node.id)
    if stub is not None and stub.status == "stub" and not node.subjects:
        target = _fill_stub(session, stub, node)
        index.add(target)
    else:
        node.status = "active"
        node.draft = {**draft, "stage": "done"}
        index.add(node)
    for name in draft.get("requires", []):
        parent = index.find(name, exclude=target.id)
        if parent is not None:
            add_edge(session, parent.id, target.id, "requires", run_id)
    for subject in node.subjects:
        parent = _resolve_entity(session, index, subject.name, target, run_id)
        subject.resolved_node_id = parent.id
        add_edge(session, parent.id, target.id, "requires", run_id)
    for edge in draft.get("edges", []):
        other = session.get(Node, edge["other"])
        if other is None or other.status not in ("active", "candidate", "stub"):
            continue
        if edge["verdict"] == "parent_of":
            add_edge(session, target.id, other.id, "requires", run_id)
        elif edge["verdict"] == "detail_of":
            add_edge(session, other.id, target.id, "requires", run_id)
        else:
            add_edge(session, target.id, other.id, edge["type"], run_id)
    session.flush()
    return target


def _pending_question_ids(session) -> set[str]:
    """Nodos que ya figuran en un trabajo node_question pendiente o en curso."""
    found: set[str] = set()
    for job in session.scalars(select(Job).where(Job.type == "node_question", Job.invalidated_at.is_(None),
                                                 Job.status.in_(["pending", "claimed"]))):
        found.update(question_node_ids(job))
    return found


def question_node_ids(job) -> list[str]:
    """Ids de nodo de un trabajo node_question (`node_ids`; los trabajos antiguos llevaban `node_id`)."""
    ids = job.payload.get("node_ids") or ([job.payload["node_id"]] if job.payload.get("node_id") else [])
    return list(ids)


def enqueue_node_questions(session, nodes: list[Node], settings) -> list[int]:
    """Encola preguntas para los nodos activos sin artefacto: un trabajo por fragmento y lote de `node_question_batch`.

    Agrupar evita pagar varias veces la sobrecarga fija de cada llamada (instrucciones, herramientas del backend);
    en `ia` cada llamada gastaba ~12,7k tokens de entrada aunque el nodo ocupara unas decenas.
    """
    taken = _pending_question_ids(session)
    by_chunk: dict[int, list[Node]] = {}
    for node in nodes:
        if node.status != "active" or not node.claim or node.chunk_id is None or node.id in taken:
            continue
        if session.scalar(select(Question.id).where(Question.node_id == node.id, Question.type == "mcq").limit(1)):
            continue
        by_chunk.setdefault(node.chunk_id, []).append(node)
        taken.add(node.id)
    jobs = []
    for chunk_id, group in by_chunk.items():
        for start in range(0, len(group), settings.node_question_batch):
            batch = group[start:start + settings.node_question_batch]
            job = Job(type="node_question", profile="generate", course_id=batch[0].course_id, chunk_id=chunk_id,
                      priority=settings.priority_bulk, payload={"node_ids": [n.id for n in batch]})
            session.add(job)
            session.flush()
            jobs.append(job.id)
    return jobs


def enqueue_node_question(session, node: Node, settings) -> int | None:
    jobs = enqueue_node_questions(session, [node], settings)
    return jobs[0] if jobs else None


def enqueue_missing_questions(session, settings) -> list[int]:
    """Red de seguridad (`graph advance`): nodos activos que quedaron sin pregunta ni trabajo."""
    active = session.scalars(select(Node).where(Node.status == "active").order_by(Node.created_at, Node.id)).all()
    return enqueue_node_questions(session, list(active), settings)


def node_question_input(session, job) -> dict:
    """Entrada de node_question, calculada al reclamar: por nodo, su claim, su cita y los claims de sus padres inmediatos."""
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None:
        return dict(job.payload)
    items = []
    for node_id in question_node_ids(job):
        node = session.get(Node, node_id)
        if node is None:
            continue
        parents = [session.get(Node, e.parent_id) for e in session.scalars(
            select(NodeEdge).where(NodeEdge.child_id == node.id, NodeEdge.type == "requires"))]
        quote = next((e.quote for e in node.evidence if e.quote and e.retired_at is None), None)
        items.append({"node": {"id": node.id, "name": node.name, "claim": node.claim, "quote": quote,
                               "semantic_type": node.semantic_type, "provenance": node.provenance},
                      "parents": [{"name": p.name, "claim": p.claim} for p in parents if p is not None and p.claim]})
    return {"nodes": items, "language": chunk.document.language, "heading_path": chunk.heading_path}


def _detach_rejected(session, node: Node) -> None:
    """Un nodo rechazado no sostiene aristas ni resuelve sujetos (las del juez pueden haberlo apuntado como vecino)."""
    session.flush()
    for edge in session.scalars(select(NodeEdge).where((NodeEdge.parent_id == node.id) | (NodeEdge.child_id == node.id))):
        session.delete(edge)
    for subject in session.scalars(select(NodeSubject).where(NodeSubject.resolved_node_id == node.id)):
        subject.resolved_node_id = None


def process_verify_nodes(session, job, output, settings, embedder, run):
    from .results import ResultConflictError, ResultValidationError
    ids = [n["id"] for n in job.payload["nodes"]]
    received = [item["id"] for item in output["items"]]
    if len(received) != len(ids) or set(received) != set(ids) or len(set(received)) != len(received):
        raise ResultValidationError("verificación inválida", ["items debe contener todos los ids exactamente una vez"])
    for item in output["items"]:
        if (item["v"] == "ok") != (item["c"] is None):
            raise ResultValidationError("verificación inválida", ["ok requiere categoría nula y bad requiere categoría"])
    nodes = {nid: session.get(Node, nid) for nid in ids}
    waiting = all(n is not None and ((n.status == "candidate" and (n.draft or {}).get("stage") == "verifying")
                                     or (n.status == "stub" and (n.draft or {}).get("adopted"))) for n in nodes.values())
    if not waiting:
        raise ResultConflictError("los nodos ya no esperan esta verificación")
    index = EntityIndex(session)
    activated, rejected = [], []
    ok_items = []
    for item in output["items"]:
        node = nodes[item["id"]]
        origin = session.get(DocumentChunk, node.chunk_id) if node.chunk_id else None
        session.add(Verification(target_kind="node", target_id=node.id, verdict=item["v"], category=item["c"],
                                 reviewer=f"{run.backend}:{run.model}", run_id=run.id, job_id=job.id,
                                 document_id=origin.document_id if origin is not None else None,
                                 heading_path=origin.heading_path if origin is not None else None))
        if item["v"] == "bad":
            if node.status == "stub":
                node.draft = {**node.draft, "adoption": "failed", "adopted": None, "failed_category": item["c"]}
            else:
                node.status, node.reject_reason = "rejected", item["c"]
                node.draft = {**(node.draft or {}), "stage": "done"}
                _detach_rejected(session, node)
            rejected.append(node.id)
        else:
            ok_items.append(node)
    for node in ok_items:  # los verificados de este lote se pueden enlazar entre sí; los rechazados, no
        if node.status == "candidate":
            index.add(node)
    for node in ok_items:
        if node.status == "stub":
            _apply_adoption(session, node, run.id)
            node.draft = {**node.draft, "adoption": "done", "adopted": None}
            target = node
            index.add(node)
        else:
            target = activate_node(session, node, index, settings, run.id)
        activated.append(target.id)
    questions = enqueue_node_questions(session, [session.get(Node, i) for i in activated], settings)
    session.flush()
    embed_new_active(session, embedder, [session.get(Node, i) for i in activated])
    return {"activated": activated, "rejected": rejected, "question_jobs": questions, **_consolidate(session, settings, job.id)}


# ---------------------------------------------------------------------------------------------------------------------
# Adopción de stubs
# ---------------------------------------------------------------------------------------------------------------------

def _consolidate(session, settings, exclude_job_id: int | None = None) -> dict:
    from .links import maybe_consolidate
    return maybe_consolidate(session, settings, exclude_job_id)


def process_link_parents(session, job, output, settings, embedder, run):
    from .links import process_link_parents as apply_links
    return apply_links(session, job, output, settings, embedder, run)


def _children(session, node: Node) -> list[Node]:
    return [session.get(Node, e.child_id) for e in session.scalars(
        select(NodeEdge).where(NodeEdge.parent_id == node.id, NodeEdge.type == "requires"))]


def maybe_adopt(session, settings, exclude_job_id: int | None = None) -> list[int]:
    """Encola la adopción de los stubs pendientes cuando ya no quedan trabajos de nodos en curso.

    El trabajo que está entregando su resultado sigue `claimed` hasta que el Core lo acepta: se excluye.
    Los stubs de un mismo documento van juntos, en lotes de `graph_adopt_batch`.
    """
    busy = session.scalar(select(Job.id).where(Job.type.in_(("extract_nodes", "judge_nodes", "verify_nodes")),
                                               Job.status.in_(["pending", "claimed"]),
                                               Job.id != (exclude_job_id or 0)).limit(1))
    pending_nodes = session.scalar(select(Node.id).where(Node.status == "candidate").limit(1))
    if busy is not None or pending_nodes is not None:
        return []
    entries = []
    for stub in session.scalars(select(Node).where(Node.status == "stub").order_by(Node.created_at, Node.id)):
        if (stub.draft or {}).get("adoption") != "pending":
            continue
        children = [c for c in _children(session, stub) if c is not None and c.status == "active" and c.claim]
        entry = adoption_entry(session, stub, children) if children else None
        if entry is not None:
            entries.append(entry)
    return enqueue_adoptions(session, entries, settings)


def adoption_entry(session, stub: Node, children: list[Node]) -> dict | None:
    """Datos de adopción de un stub: sus hijos y la sección del apunte que lo define, si existe. None si no hay de dónde partir."""
    first = next((c for c in children if c.chunk_id), None)
    if first is None:
        return None
    document = session.get(DocumentChunk, first.chunk_id).document
    key = entity_key(stub.name)
    section = None
    hinted_id = (stub.draft or {}).get("section_chunk_id")  # chunk que eligió link_parents como definidor
    hinted = session.get(DocumentChunk, hinted_id) if hinted_id else None
    if hinted is not None and hinted.retired_at is None:
        section = hinted
    else:
        for chunk in sorted((c for c in document.chunks if c.retired_at is None), key=lambda c: (c.ordinal, c.id)):
            leaf = chunk.heading_path.split(" > ")[-1] if chunk.heading_path else ""
            if entity_key(leaf) == key or (key and key in entity_key(leaf).split()):
                section = chunk
                break
    kids = []
    for child in children[:6]:
        quote = next((e.quote for e in child.evidence if e.quote), None)
        kids.append({"name": child.name, "claim": child.claim, "quote": quote})
    item = {"stub": {"id": stub.id, "name": stub.name}, "children": kids,
            "section": None if section is None else {"chunk_id": section.id, "heading_path": section.heading_path,
                                                    "content": section.content}}
    return {"stub": stub, "item": item, "document": document, "first_chunk_id": first.chunk_id}


def enqueue_adoptions(session, entries: list[dict], settings) -> list[int]:
    """Un trabajo adopt_stub por documento y lote de `graph_adopt_batch` stubs."""
    by_document: dict[tuple, list[dict]] = {}
    for entry in entries:
        by_document.setdefault((entry["stub"].course_id, entry["document"].id), []).append(entry)
    jobs = []
    for group in by_document.values():
        for start in range(0, len(group), settings.graph_adopt_batch):
            batch = group[start:start + settings.graph_adopt_batch]
            job = Job(type="adopt_stub", profile="generate", course_id=batch[0]["stub"].course_id,
                      chunk_id=batch[0]["first_chunk_id"], priority=settings.priority_bulk,
                      payload={"stubs": [e["item"] for e in batch], "allow_external": bool(settings.graph_external_parents),
                               "language": batch[0]["document"].language})
            session.add(job)
            for entry in batch:
                entry["stub"].draft = {**(entry["stub"].draft or {}), "adoption": "queued",
                                       "first_chunk_id": entry["first_chunk_id"]}
            session.flush()
            jobs.append(job.id)
    return jobs


def process_adopt_stub(session, job, output, settings, embedder, run):
    from .results import ResultConflictError
    entries = {item["stub"]["id"]: item for item in job.payload["stubs"]}
    stubs = {sid: session.get(Node, sid) for sid in entries}
    results, skipped, adopted = {}, [], []
    for item in output["items"]:
        stub = stubs[item["id"]]
        if stub is None or stub.status != "stub":
            skipped.append(item["id"])
            continue
        result, section = item["result"], entries[stub.id].get("section")
        if result == "external" and not settings.graph_external_parents:
            result = "none"
        if result == "text" and not (section and quote_in(item.get("quote") or "", section["content"])):
            result = "none"  # la cita no figura en la sección: no se acepta (ni se degrada a otra fuente)
        if result in ("text", "inferred", "external") and not (item.get("claim") or "").strip():
            result = "none"
        results[stub.id] = result
        if result == "none":
            stub.draft = {**(stub.draft or {}), "adoption": "none"}
            continue
        quote = (item.get("quote") or "").strip()
        chunk_id = section["chunk_id"] if result == "text" else stub.draft.get("first_chunk_id")
        stub.draft = {**stub.draft, "adoption": "verifying", "adopted": {
            "claim": item["claim"].strip(), "semantic_type": item.get("semantic_type") or "definition",
            "provenance": result, "chunk_id": chunk_id, "quote": quote or None,
            "children": entries[stub.id]["children"], "run_id": run.id,
            "evidence": [{"kind": "text", "quote": quote}] if result == "text" else None}}
        adopted.append(stub)
    if not results:
        raise ResultConflictError("los stubs ya no esperan adopción")
    session.flush()
    return {"results": results, "skipped": skipped, "verify_jobs": enqueue_node_verification(session, adopted, settings)}


def _apply_adoption(session, stub: Node, run_id) -> None:
    proposal = stub.draft["adopted"]
    stub.claim, stub.semantic_type, stub.provenance = proposal["claim"], proposal["semantic_type"], proposal["provenance"]
    stub.status, stub.chunk_id, stub.run_id = "active", proposal["chunk_id"], proposal.get("run_id") or run_id
    chunk = session.get(DocumentChunk, proposal["chunk_id"]) if proposal["chunk_id"] else None
    stub.course_id = stub.course_id or (chunk.document.course_id if chunk else None)
    session.add(NodeEvidence(node_id=stub.id, chunk_id=proposal["chunk_id"], quote=proposal.get("quote"),
                             kind=proposal["provenance"], run_id=stub.run_id,
                             locator=chunk.heading_path if chunk else ""))
    session.flush()


def embed_new_active(session, embedder, nodes: list[Node]) -> None:
    """Vectoriza los nodos adoptados (los extraídos ya llegaron con vector)."""
    missing = [n for n in nodes if n.embedded_at is None and n.claim]
    if not missing:
        return
    vectors = embedder.embed([embed_text(n) for n in missing])
    if vectors is None:
        return
    for node, vector in zip(missing, vectors):
        insert_node_vector(session, node.id, vector)
        node.embedded_at = utcnow()


# ---------------------------------------------------------------------------------------------------------------------
# Pregunta por nodo
# ---------------------------------------------------------------------------------------------------------------------

def flush_question_verification(session, job, chunk, settings) -> list[int]:
    """Verifica juntas las preguntas de un fragmento: se espera a que no queden preguntas por generar de él.

    Lo llama TODO trabajo node_question al terminar, también el que activa sus preguntas sin verificarlas (padre adoptivo):
    si fuera el último del fragmento y no llamara, las preguntas que dejaron esperando los anteriores no se verificarían nunca.
    Se saltan las que ya viajan en una verificación o están en corrección.
    """
    from .verification import enqueue_waiting, in_flight_question_ids
    session.flush()  # sin autoflush: las preguntas activadas por este trabajo deben dejar de figurar como pendientes
    if session.scalar(select(Job.id).where(Job.type == "node_question", Job.chunk_id == chunk.id, Job.id != job.id,
                                           Job.invalidated_at.is_(None), Job.status.in_(["pending", "claimed"])).limit(1)):
        return []
    busy = in_flight_question_ids(session)
    waiting = [q for q in session.scalars(select(Question).where(
        Question.chunk_id == chunk.id, Question.status == "pending_verification", Question.node_id.is_not(None))
        .order_by(Question.created_at, Question.id)) if q.id not in busy]
    return [verify.id for verify in enqueue_waiting(session, job, chunk, waiting, settings)]


def process_node_question(session, job, output, settings, embedder, run):
    from .questions import create_reviewable_question
    from .results import ResultConflictError, ResultValidationError
    from .validation import validate_questions
    chunk = session.get(DocumentChunk, job.chunk_id) if job.chunk_id else None
    if chunk is None or chunk.retired_at is not None or chunk.document.deleted_at is not None:
        raise ResultValidationError("chunk origen ya no existe")
    expected = set(question_node_ids(job))
    items = output["questions"]
    if not items or len({i["node_id"] for i in items}) != len(items) or not {i["node_id"] for i in items} <= expected:
        raise ResultValidationError("preguntas inválidas", ["cada node_id debe ser de este trabajo y no repetirse"])
    def kind_of(node_id):
        node = session.get(Node, node_id)
        return SEMANTIC_TO_KIND.get((node.semantic_type if node is not None else None) or "fact", "concept")
    payloads, errors = validate_questions(
        {"questions": [{**{k: v for k, v in i.items() if k != "node_id"}, "kind": kind_of(i["node_id"]), "difficulty": 2}
                       for i in items],
         "skipped_reason": None, "journal_entry": output["journal_entry"]}, len(items), settings)
    if errors:
        raise ResultValidationError("pregunta inválida", errors)
    created, activated, skipped = [], [], []
    for item, payload in zip(items, payloads):
        node = session.get(Node, item["node_id"])
        if (node is None or node.status != "active"
                or session.scalar(select(Question.id).where(Question.node_id == node.id, Question.type == "mcq").limit(1))):
            skipped.append(item["node_id"])  # ya no está activo o ya tiene pregunta: el resto del lote sigue valiendo
            continue
        question = create_reviewable_question(
            session, course_id=node.course_id or job.course_id, chunk_id=chunk.id, run_id=run.id, node_id=node.id,
            source_document_id=chunk.document_id, payload=payload, status="pending_verification")
        created.append(question.id)
        if node.provenance != "text":
            # Padre adoptivo (inferido/externo): el nodo ya se verificó contra la evidencia de sus hijos y el fragmento no
            # lo define, así que la verificación contra el fragmento no aplica. Se activa con la etiqueta de atención.
            question.status = "active"
            session.add(Verification(target_kind="question", target_id=question.id, verdict="ok", reviewer="core:node",
                                     run_id=run.id, job_id=job.id, document_id=chunk.document_id))
            activated.append(question.id)
    if not created and skipped:
        raise ResultConflictError("los nodos ya no necesitan pregunta")
    verify = flush_question_verification(session, job, chunk, settings)
    return {"questions": created, "activated": activated, "skipped": skipped,
            "verify_job_id": verify[0] if verify else None, "verify_jobs": verify}


# ---------------------------------------------------------------------------------------------------------------------
# Salud del grafo
# ---------------------------------------------------------------------------------------------------------------------

def reset_questions(session) -> int:
    """Borra las preguntas anteriores al grafo (D15). El llamador hace la copia de seguridad antes."""
    count = session.execute(text("SELECT COUNT(*) FROM questions")).scalar()
    for table in ("question_flags", "review_logs", "question_states", "vec_questions", "questions"):
        session.execute(text(f"DELETE FROM {table}"))
    return count


def graph_stats(session) -> dict:
    """Métricas de forma del grafo, solo con SQL."""
    def one(sql):
        return session.execute(text(sql)).scalar() or 0
    stats = {"nodes_by_status": dict(session.execute(text("SELECT status, COUNT(*) FROM nodes GROUP BY status")).fetchall()),
             "provenance": dict(session.execute(text("SELECT provenance, COUNT(*) FROM nodes WHERE status='active' GROUP BY provenance")).fetchall()),
             "semantic_types": dict(session.execute(text("SELECT semantic_type, COUNT(*) FROM nodes WHERE status='active' GROUP BY semantic_type")).fetchall()),
             "edges": dict(session.execute(text("SELECT type, COUNT(*) FROM node_edges GROUP BY type")).fetchall()),
             "orphans": one("SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND NOT EXISTS (SELECT 1 FROM node_edges e WHERE e.child_id=n.id AND e.type='requires')"),
             "roots_with_children": one("SELECT COUNT(DISTINCT parent_id) FROM node_edges WHERE type='requires'"),
             "leaves": one("SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND NOT EXISTS (SELECT 1 FROM node_edges e WHERE e.parent_id=n.id AND e.type='requires')"),
             "questions_with_node": one("SELECT COUNT(*) FROM questions WHERE node_id IS NOT NULL AND status='active'"),
             "duplicates_by_reason": dict(session.execute(text("SELECT reject_reason, COUNT(*) FROM nodes WHERE status='duplicate' GROUP BY reject_reason")).fetchall()),
             "rejected_by_reason": dict(session.execute(text("SELECT reject_reason, COUNT(*) FROM nodes WHERE status='rejected' GROUP BY reject_reason")).fetchall()),
             "single_source": one("SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND (SELECT COUNT(*) FROM node_evidence e WHERE e.node_id=n.id AND e.retired_at IS NULL) <= 1"),
             "multi_source": one("SELECT COUNT(*) FROM nodes n WHERE n.status='active' AND (SELECT COUNT(*) FROM node_evidence e WHERE e.node_id=n.id AND e.retired_at IS NULL) > 1"),
             "tokens": dict(zip(("in", "out"), session.execute(text(
                 "SELECT COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0) FROM generation_runs WHERE kind IN "
                 "('extract_nodes','judge_nodes','verify_nodes','adopt_stub','node_question')")).fetchone()))}
    return stats
