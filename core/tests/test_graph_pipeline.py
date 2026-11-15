"""Pipeline del grafo de conocimiento (docs/GRAFO.md): extracción, duplicados, juez, verificación, stubs y preguntas."""
import math

import pytest
from sqlalchemy import select

from flashback_core.models import Job, Node, NodeAlias, NodeEdge, NodeEvidence, Question
from flashback_core.services import nodes as graph
from flashback_core.services.results import validate_output
from tests.conftest import NOTES_MD, headers
from tests.helpers import setup_document

BFS_QUOTE = "BFS recorre el grafo por niveles usando una cola FIFO."
DFS_QUOTE = "DFS explora en profundidad usando una pila o recursión."
GOOD_QUESTION = {"statement": "¿Qué estructura de datos usa BFS para recorrer el grafo por niveles?", "answer": "Una cola FIFO.",
                 "distractors": ["Una pila.", "Un montículo.", "Un árbol binario.", "Una tabla hash.", "Una lista circular."],
                 "explanation": ("BFS visita primero todos los vértices de un nivel antes de pasar al siguiente, y para respetar ese orden "
                                 "necesita atender antes al que llegó antes: una cola FIFO. Una pila, en cambio, devolvería primero el "
                                 "último vértice descubierto y produciría un recorrido en profundidad, que es lo que hace DFS.")}


def vector(angle):
    return [math.cos(angle), math.sin(angle)] + [0.0] * 766


def node_item(name, claim, quote, subjects=(), requires=(), semantic_type="definition"):
    return {"name": name, "claim": claim, "semantic_type": semantic_type, "quote": quote,
            "subjects": list(subjects), "requires": list(requires)}


def send(client, job_id, data):
    response = client.post(f"/jobs/{job_id}/result", headers=headers("worker"),
                           json={"worker_id": "fake", "output": data, "run": {"backend": "fake", "model": "m"}})
    assert response.status_code == 200, response.text
    return response.json()["outcome"]


def extraction(*nodes):
    return {"nodes": list(nodes), "skipped_reason": None, "journal_entry": "Extraído."}


def verdicts(*pairs):
    return {"items": [{"id": i, "c": c, "v": v} for i, v, c in pairs], "journal_entry": "Verificado."}


@pytest.fixture
def doc(client, session, settings, embedder):
    embedder.up = True
    return setup_document(client, session, settings, NOTES_MD)


def chunk_with(document, text):
    return next(c for c in document.chunks if text in c.content)


def run_extraction(client, session, settings, chunk, *nodes):
    job_id = graph.enqueue_extraction(session, chunk, settings)
    session.commit()
    return job_id, send(client, job_id, extraction(*nodes))


def jobs_of(session, kind):
    return list(session.scalars(select(Job).where(Job.type == kind).order_by(Job.id)))


def test_extraction_creates_candidates_and_verification_without_neighbors(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, outcome = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Detalle de BFS", "La complejidad de BFS es O(V + E).", "Su complejidad es O(V + E) en listas de adyacencia.",
                  subjects=["BFS"], semantic_type="property"))
    assert len(outcome["created"]) == 2 and not outcome["rejected"]
    session.expire_all()
    verify = jobs_of(session, "verify_nodes")
    assert len(verify) == 1 and verify[0].payload["fragment"]["chunk_id"] == chunk.id
    assert {n["name"] for n in verify[0].payload["nodes"]} == {"BFS", "Detalle de BFS"}
    assert not jobs_of(session, "judge_nodes")


def test_quote_must_be_in_source(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, outcome = run_extraction(client, session, settings, chunk,
        node_item("Inventado", "Algo que no está.", "Esta frase no aparece en el fragmento."))
    assert len(outcome["rejected"]) == 1 and not outcome["created"]
    session.expire_all()
    assert session.get(Node, outcome["rejected"][0]).reject_reason == "quote_not_in_source"


def test_quote_matches_ignoring_markdown_and_spacing(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, outcome = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", "bfs  recorre el grafo\npor niveles usando una cola FIFO."))
    assert len(outcome["created"]) == 1


def test_exact_duplicate_is_discarded_and_learns_alias_and_evidence(client, session, settings, doc):
    first, second = chunk_with(doc, "BFS recorre"), chunk_with(doc, "DFS explora")
    _, a = run_extraction(client, session, settings, first, node_item("BFS", "BFS recorre un grafo por niveles.", BFS_QUOTE))
    session.expire_all()
    node = session.get(Node, a["created"][0])
    node.status, node.draft = "active", {"stage": "done"}
    session.commit()
    _, b = run_extraction(client, session, settings, second,
        node_item("Búsqueda en anchura", "BFS recorre un grafo por niveles.", DFS_QUOTE))
    assert len(b["duplicates"]) == 1 and not b["created"]
    session.expire_all()
    kept = session.get(Node, a["created"][0])
    assert any(alias.alias == "Búsqueda en anchura" and alias.origin == "learned" for alias in kept.aliases)
    assert len(kept.evidence) == 2


def test_judge_same_discards_new_distinct_adds_related(client, session, settings, embedder, doc):
    first, second = chunk_with(doc, "BFS recorre"), chunk_with(doc, "DFS explora")
    embedder.vectors["BFS: BFS recorre un grafo por niveles."] = vector(0.0)
    _, a = run_extraction(client, session, settings, first, node_item("BFS", "BFS recorre un grafo por niveles.", BFS_QUOTE))
    session.expire_all()
    old = session.get(Node, a["created"][0])
    old.status, old.draft = "active", {"stage": "done"}
    session.commit()
    embedder.vectors["Búsqueda en anchura: BFS visita los vértices nivel a nivel."] = vector(0.05)
    embedder.vectors["DFS: DFS explora en profundidad con una pila."] = vector(0.2)
    _, b = run_extraction(client, session, settings, second,
        node_item("Búsqueda en anchura", "BFS visita los vértices nivel a nivel.", DFS_QUOTE),
        node_item("DFS", "DFS explora en profundidad con una pila.", "DFS explora en profundidad usando una pila o recursión."))
    session.expire_all()
    judge = jobs_of(session, "judge_nodes")
    assert len(judge) == 1
    items = {i["candidate"]["name"]: i for i in judge[0].payload["items"]}
    assert set(items) == {"Búsqueda en anchura", "DFS"}
    assert items["Búsqueda en anchura"]["neighbors"][0]["id"] == old.id
    assert not any(v["id"] for v in jobs_of(session, "verify_nodes")[0].payload["nodes"] if v["name"] == "Búsqueda en anchura") \
        if jobs_of(session, "verify_nodes") else True
    same, distinct = (items["Búsqueda en anchura"], items["DFS"])
    send(client, judge[0].id, {"items": [
        {"id": same["id"], "verdicts": [{"neighbor_id": same["neighbors"][0]["id"], "v": "same"}]},
        {"id": distinct["id"], "verdicts": [{"neighbor_id": distinct["neighbors"][0]["id"], "v": "distinct"}]}],
        "journal_entry": "Juzgado."})
    session.expire_all()
    assert session.get(Node, same["id"]).status == "duplicate" and session.get(Node, same["id"]).duplicate_of == old.id
    assert session.get(Node, distinct["id"]).draft["stage"] == "verifying"
    verify = jobs_of(session, "verify_nodes")[-1]
    assert [n["id"] for n in verify.payload["nodes"]] == [distinct["id"]]
    send(client, verify.id, verdicts((distinct["id"], "ok", None)))
    session.expire_all()
    assert session.get(Node, distinct["id"]).status == "active"
    related = session.get(NodeEdge, tuple(sorted((old.id, distinct["id"])) + ["related"]))
    assert related is not None


def test_subject_creates_stub_then_definition_fills_it(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("Complejidad de BFS", "BFS cuesta O(V + E) con listas de adyacencia.", "Su complejidad es O(V + E) en listas de adyacencia.",
                  subjects=["BFS"], semantic_type="property"))
    child = out["created"][0]
    verify = jobs_of(session, "verify_nodes")[-1]
    send(client, verify.id, verdicts((child, "ok", None)))
    session.expire_all()
    stub = session.scalars(select(Node).where(Node.status == "stub")).one()
    assert stub.name == "BFS" and stub.claim is None
    assert session.get(NodeEdge, (stub.id, child, "requires")) is not None
    # el stub no tiene artefacto, pero su hijo sí: el nodo hijo ya genera pregunta
    assert any(child in j.payload["node_ids"] for j in jobs_of(session, "node_question"))
    # una definición posterior de la entidad rellena el stub y no crea otro nodo
    other = chunk_with(doc, "DFS explora")
    _, out2 = run_extraction(client, session, settings, other,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola FIFO.", DFS_QUOTE))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((out2["created"][0], "ok", None)))
    session.expire_all()
    filled = session.get(Node, stub.id)
    assert filled.status == "active" and filled.claim.startswith("BFS recorre")
    assert session.get(Node, out2["created"][0]).status == "duplicate"
    assert len(session.scalars(select(Node).where(Node.name == "BFS", Node.status == "active")).all()) == 1


def test_requires_inside_batch_and_cycle_guard(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("A", "Concepto A con una idea.", BFS_QUOTE, requires=["B"]),
        node_item("B", "Concepto B con otra idea.", "Marca los vértices visitados para no repetir.", requires=["A"]))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts(*[(i, "ok", None) for i in out["created"]]))
    session.expire_all()
    edges = session.scalars(select(NodeEdge).where(NodeEdge.type == "requires")).all()
    assert len(edges) == 1  # la segunda arista cerraría un ciclo


def test_verification_rejects_node(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk, node_item("BFS", "BFS recorre un grafo por niveles.", BFS_QUOTE))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((out["created"][0], "bad", "trivia")))
    session.expire_all()
    node = session.get(Node, out["created"][0])
    assert node.status == "rejected" and node.reject_reason == "trivia"
    assert not jobs_of(session, "node_question")


def test_node_question_flow_and_one_question_per_node(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk, node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((out["created"][0], "ok", None)))
    qjob = jobs_of(session, "node_question")[-1]
    data = client.post("/jobs/claim", headers=headers("worker"), json={"worker_id": "w", "profiles": ["generate"],
                                                                      "job_types": ["node_question"]})
    session.expire_all()
    outcome = send(client, qjob.id, {"questions": [{**GOOD_QUESTION, "node_id": out["created"][0]}], "journal_entry": "Pregunta."})
    session.expire_all()
    question = session.scalars(select(Question).where(Question.node_id == out["created"][0])).one()
    assert question.status == "pending_verification" and outcome["verify_job_id"]
    verify = jobs_of(session, "verify_questions")[-1]
    assert verify.payload["fragment"]["chunk_id"] == chunk.id
    from tests.test_verification_pipeline import decision
    send(client, verify.id, decision(question.id, "ok"))
    session.expire_all()
    assert session.get(Question, question.id).status == "active"
    assert graph.enqueue_node_question(session, session.get(Node, out["created"][0]), settings) is None


def test_adoption_text_inferred_and_external(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("Complejidad de BFS", "BFS cuesta O(V + E) con listas de adyacencia.", "Su complejidad es O(V + E) en listas de adyacencia.",
                  subjects=["BFS"], semantic_type="property"))
    child = out["created"][0]
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((child, "ok", None)))
    session.expire_all()
    adopt = jobs_of(session, "adopt_stub")
    assert len(adopt) == 1 and adopt[0].payload["children"][0]["name"] == "Complejidad de BFS"
    assert adopt[0].payload["allow_external"] is True
    errors = validate_output(adopt[0], {"result": "external", "claim": "x", "semantic_type": "definition", "quote": None,
                                         "journal_entry": "e"}, settings)
    assert not errors
    settings_off = settings.model_copy(update={"graph_external_parents": False})
    adopt[0].payload = {**adopt[0].payload, "allow_external": False}
    assert any("external" in e for e in validate_output(adopt[0], {"result": "external", "claim": "x", "semantic_type": "definition",
                                                                    "quote": None, "journal_entry": "e"}, settings_off))
    adopt[0].payload = {**adopt[0].payload, "allow_external": True}
    session.commit()
    result = send(client, adopt[0].id, {"result": "inferred", "claim": "BFS es un recorrido de grafos cuya complejidad es O(V + E).",
                                         "semantic_type": "definition", "quote": None, "journal_entry": "Adoptado."})
    assert result["result"] == "inferred"
    session.expire_all()
    stub = session.get(Node, adopt[0].payload["stub"]["id"])
    assert stub.status == "stub" and stub.draft["adoption"] == "verifying"
    verify = jobs_of(session, "verify_nodes")[-1]
    assert verify.payload["nodes"][0]["provenance"] == "inferred"
    assert verify.payload["nodes"][0]["evidence"][0]["kind"] == "child"
    send(client, verify.id, verdicts((stub.id, "ok", None)))
    session.expire_all()
    stub = session.get(Node, stub.id)
    assert stub.status == "active" and stub.provenance == "inferred"
    assert any(e.kind == "inferred" for e in stub.evidence)
    qjob = jobs_of(session, "node_question")[-1]
    assert qjob.payload["node_ids"] == [stub.id]
    send(client, qjob.id, {"questions": [{**GOOD_QUESTION, "node_id": stub.id}], "journal_entry": "Pregunta."})
    session.expire_all()
    question = session.scalars(select(Question).where(Question.node_id == stub.id)).one()
    assert question.status == "active"  # padre adoptivo: se activa con etiqueta de atención, sin verificar contra el fragmento


def test_adoption_text_requires_literal_quote_from_section(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("Complejidad de BFS", "BFS cuesta O(V + E) con listas de adyacencia.", "Su complejidad es O(V + E) en listas de adyacencia.",
                  subjects=["BFS"], semantic_type="property"))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((out["created"][0], "ok", None)))
    adopt = jobs_of(session, "adopt_stub")[0]
    assert adopt.payload["section"] and adopt.payload["section"]["heading_path"].endswith("BFS")
    result = send(client, adopt.id, {"result": "text", "claim": "BFS recorre por niveles.", "semantic_type": "definition",
                                      "quote": "Frase que no existe en la sección.", "journal_entry": "Adoptado."})
    assert result["result"] == "none"  # una cita inventada no se acepta


def test_unique_question_per_node(session, settings, doc):
    node = Node(name="X", claim="x", status="active", course_id=doc.course_id, chunk_id=doc.chunks[0].id)
    session.add(node)
    session.flush()
    from flashback_core.services.questions import create_reviewable_question
    from tests.helpers import PAYLOAD
    create_reviewable_question(session, course_id=doc.course_id, chunk_id=doc.chunks[0].id, node_id=node.id, payload=dict(PAYLOAD))
    session.commit()
    with pytest.raises(Exception):
        create_reviewable_question(session, course_id=doc.course_id, chunk_id=doc.chunks[0].id, node_id=node.id, payload=dict(PAYLOAD))
        session.commit()
    session.rollback()


def test_graph_stats(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    run_extraction(client, session, settings, chunk, node_item("BFS", "BFS recorre un grafo por niveles.", BFS_QUOTE))
    stats = graph.graph_stats(session)
    assert stats["nodes_by_status"] == {"candidate": 1}


def test_same_edge_from_subject_requires_and_judge_is_created_once(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Complejidad de BFS", "BFS cuesta O(V + E) con listas de adyacencia.",
                  "Su complejidad es O(V + E) en listas de adyacencia.", subjects=["BFS", "bfs"], requires=["BFS"],
                  semantic_type="property"))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts(*[(i, "ok", None) for i in out["created"]]))
    session.expire_all()
    assert len(session.scalars(select(NodeEdge).where(NodeEdge.type == "requires")).all()) == 1


def test_questions_of_a_chunk_are_verified_together(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Visitados", "BFS marca los vértices visitados para no repetirlos.", "Marca los vértices visitados para no repetir.",
                  subjects=["BFS"], semantic_type="property"))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts(*[(i, "ok", None) for i in out["created"]]))
    (qjob,) = jobs_of(session, "node_question")  # los dos nodos del fragmento van en un solo trabajo
    assert sorted(qjob.payload["node_ids"]) == sorted(out["created"])
    other = {**GOOD_QUESTION, "statement": "¿Para qué marca BFS los vértices visitados durante el recorrido?", "answer": "Para no repetirlos."}
    result = send(client, qjob.id, {"questions": [{**GOOD_QUESTION, "node_id": out["created"][0]},
                                                  {**other, "node_id": out["created"][1]}], "journal_entry": "P."})
    assert result["verify_job_id"] and len(result["questions"]) == 2
    verify = jobs_of(session, "verify_questions")
    assert len(verify) == 1 and len(verify[0].payload["questions"]) == 2


def test_node_questions_are_grouped_per_chunk_and_batch(client, session, settings, doc):
    a, b = chunk_with(doc, "BFS recorre"), chunk_with(doc, "DFS explora")
    _, out_a = run_extraction(client, session, settings, a,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Visitados", "BFS marca los vértices visitados para no repetirlos.", "Marca los vértices visitados para no repetir.",
                  subjects=["BFS"], semantic_type="property"))
    _, out_b = run_extraction(client, session, settings, b, node_item("DFS", "DFS explora en profundidad con una pila.", DFS_QUOTE))
    for job in jobs_of(session, "verify_nodes"):
        send(client, job.id, verdicts(*[(i["id"], "ok", None) for i in job.payload["nodes"]]))
    session.expire_all()
    jobs = jobs_of(session, "node_question")
    assert sorted(len(j.payload["node_ids"]) for j in jobs) == [1, 2]  # un trabajo por fragmento, no uno por nodo
    assert {j.chunk_id for j in jobs} == {a.id, b.id}
    # idempotente, y el lote se parte según node_question_batch
    nodes = [session.get(Node, i) for i in out_a["created"] + out_b["created"]]
    assert graph.enqueue_node_questions(session, nodes, settings) == []
    for job in jobs:
        job.status = "done"
    session.commit()
    small = settings.model_copy(update={"node_question_batch": 1})
    assert len(graph.enqueue_node_questions(session, nodes, small)) == 3


def test_node_question_output_rejects_foreign_or_repeated_node_ids(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk, node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE))
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((out["created"][0], "ok", None)))
    session.expire_all()
    qjob = jobs_of(session, "node_question")[-1]
    ours = {**GOOD_QUESTION, "node_id": out["created"][0]}
    assert not validate_output(qjob, {"questions": [ours], "journal_entry": "e"}, settings)
    assert validate_output(qjob, {"questions": [{**GOOD_QUESTION, "node_id": "otro"}], "journal_entry": "e"}, settings)
    assert validate_output(qjob, {"questions": [ours, ours], "journal_entry": "e"}, settings)


def test_rejected_candidate_is_not_resolved_as_parent_and_a_stub_is_created(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Detalle de BFS", "La complejidad de BFS es O(V + E).", "Su complejidad es O(V + E) en listas de adyacencia.",
                  subjects=["BFS"], semantic_type="property"))
    parent, child = out["created"]
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((parent, "bad", "unsupported"), (child, "ok", None)))
    session.expire_all()
    assert session.get(Node, parent).status == "rejected"
    stub = session.scalars(select(Node).where(Node.status == "stub")).one()  # el sujeto crea un stub, no apunta al rechazado
    assert stub.name == "BFS" and stub.id != parent
    assert session.get(NodeEdge, (stub.id, child, "requires")) is not None
    assert not session.scalars(select(NodeEdge).where((NodeEdge.parent_id == parent) | (NodeEdge.child_id == parent))).all()


def test_edges_to_a_candidate_are_dropped_when_it_is_rejected(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Visitados", "BFS marca los vértices visitados para no repetirlos.", "Marca los vértices visitados para no repetir.",
                  semantic_type="property"))
    a, b = out["created"]
    node_a = session.get(Node, a)
    graph.add_edge(session, b, a, "related", None)  # arista del juez hacia un vecino todavía candidato
    session.commit()
    send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((a, "bad", "unsupported"), (b, "ok", None)))
    session.expire_all()
    assert not session.scalars(select(NodeEdge)).all()


def test_extraction_and_verification_carry_neighbor_chunks_as_context(client, session, settings, doc):
    bfs, dfs = chunk_with(doc, "BFS recorre"), chunk_with(doc, "DFS explora")
    assert bfs.parent_path == dfs.parent_path and bfs.ordinal + 1 == dfs.ordinal
    size = settings.generation_neighbor_chars
    payload = graph.extraction_payload(doc, dfs, settings)
    assert payload["background_before"] == bfs.content[-size:]  # el apartado anterior, solo como contexto
    assert graph.extraction_payload(doc, bfs, settings)["background_after"] == dfs.content[:size]
    fragment = graph.fragment_of(dfs, settings)
    assert fragment["content"] == dfs.content and fragment["background_before"] == bfs.content[-size:]
    assert graph.fragment_of(dfs, settings.model_copy(update={"generation_neighbor_chars": 0}))["background_before"] == ""


def test_judge_defaults_calibrated(settings):
    assert settings.node_judge_threshold == 0.88 and settings.node_judge_max_candidates == 6


# ---------------------------------------------------------------------------------------------------------------------
# link_parents: consolidación de padres
# ---------------------------------------------------------------------------------------------------------------------

def active_node(session, doc, chunk, name, claim, semantic_type="property"):
    node = Node(name=name, claim=claim, semantic_type=semantic_type, status="active", provenance="text",
                chunk_id=chunk.id, course_id=doc.course_id, draft={"stage": "done"})
    session.add(node)
    session.flush()
    return node


def link_result(*items):
    return {"items": [{"id": i, "decision": d, "parents": p} for i, d, p in items], "journal_entry": "Enlazado."}


def parent_ref(node_id=None, new_name=None, chunk_id=None):
    return {"node_id": node_id, "new_name": new_name, "chunk_id": chunk_id}


def test_orphan_non_definition_node_gets_link_job_before_adoption(client, session, settings, doc):
    chunk = chunk_with(doc, "BFS recorre")
    _, out = run_extraction(client, session, settings, chunk,
        node_item("BFS", "BFS recorre un grafo por niveles con una cola.", BFS_QUOTE),
        node_item("Visitados", "BFS marca los vértices visitados para no repetirlos.", "Marca los vértices visitados para no repetir.",
                  semantic_type="property"))
    bfs, detail = out["created"]
    outcome = send(client, jobs_of(session, "verify_nodes")[-1].id, verdicts((bfs, "ok", None), (detail, "ok", None)))
    session.expire_all()
    (job,) = jobs_of(session, "link_parents")  # el nodo sin padre y no definition se consolida; la definición es raíz
    assert outcome["link_jobs"] == [job.id] and outcome["adopt_jobs"] == []
    (item,) = job.payload["nodes"]
    assert item["id"] == detail and bfs in item["candidate_nodes"] and chunk.id in item["candidate_chunks"]
    assert job.payload["nodes_catalog"][bfs]["name"] == "BFS" and str(chunk.id) in job.payload["chunks_catalog"]
    result = send(client, job.id, link_result((detail, "link", [parent_ref(node_id=bfs)])))
    session.expire_all()
    assert result["linked"] == [detail] and session.get(NodeEdge, (bfs, detail, "requires")) is not None
    assert session.get(Node, detail).draft["parents"] == "linked"
    assert not jobs_of(session, "link_parents")[1:]  # ya consolidado: no se vuelve a encolar


def test_link_parents_new_parent_becomes_stub_with_its_defining_chunk(client, session, settings, doc):
    bfs_chunk, dfs_chunk = chunk_with(doc, "BFS recorre"), chunk_with(doc, "DFS explora")
    node = active_node(session, doc, bfs_chunk, "Complejidad de BFS", "BFS cuesta O(V + E) con listas de adyacencia.")
    session.commit()
    from flashback_core.services import links
    (job_id,) = links.enqueue_link_parents(session, settings)
    session.commit()
    send(client, job_id, link_result((node.id, "link", [parent_ref(new_name="Recorrido en anchura", chunk_id=bfs_chunk.id)])))
    session.expire_all()
    stub = session.scalars(select(Node).where(Node.status == "stub")).one()
    assert stub.name == "Recorrido en anchura" and stub.draft["section_chunk_id"] == bfs_chunk.id
    assert session.get(NodeEdge, (stub.id, node.id, "requires")) is not None
    (adopt,) = jobs_of(session, "adopt_stub")  # la adopción parte del chunk que eligió link_parents
    assert adopt.payload["section"]["chunk_id"] == bfs_chunk.id


def test_link_parents_root_and_validation(client, session, settings, doc):
    from flashback_core.services import links
    chunk = chunk_with(doc, "BFS recorre")
    node = active_node(session, doc, chunk, "Visitados", "BFS marca los vértices visitados para no repetirlos.")
    other = active_node(session, doc, chunk, "BFS", "BFS recorre un grafo por niveles con una cola.", "definition")
    session.commit()
    (job_id,) = links.enqueue_link_parents(session, settings)
    session.commit()
    job = session.get(Job, job_id)
    good = link_result((node.id, "link", [parent_ref(node_id=other.id)]))
    assert not validate_output(job, good, settings)
    assert validate_output(job, link_result((node.id, "root", [parent_ref(node_id=other.id)])), settings)   # root sin padres
    assert validate_output(job, link_result((node.id, "link", [])), settings)                              # link con padre
    assert validate_output(job, link_result((node.id, "link", [parent_ref(node_id="ajeno")])), settings)   # fuera de candidatos
    assert validate_output(job, link_result((node.id, "link", [parent_ref(new_name="X", chunk_id=99999)])), settings)
    assert validate_output(job, link_result((node.id, "link", [parent_ref(node_id=other.id, new_name="X")])), settings)
    result = send(client, job_id, link_result((node.id, "root", [])))
    session.expire_all()
    assert result["roots"] == [node.id] and session.get(Node, node.id).draft["parents"] == "root"
    assert links.eligible_nodes(session) == []


def test_link_parents_never_closes_a_cycle(client, session, settings, doc):
    from flashback_core.services import links
    chunk = chunk_with(doc, "BFS recorre")
    a = active_node(session, doc, chunk, "A", "BFS recorre un grafo por niveles con una cola.")
    b = active_node(session, doc, chunk, "B", "BFS marca los vértices visitados para no repetirlos.")
    graph.add_edge(session, a.id, b.id, "requires", None)  # B depende de A
    session.commit()
    (job_id,) = links.enqueue_link_parents(session, settings)
    session.commit()
    job = session.get(Job, job_id)
    assert [i["id"] for i in job.payload["nodes"]] == [a.id]
    assert b.id not in job.payload["nodes"][0]["candidate_nodes"]  # un descendiente nunca es candidato a padre
    job.payload = {**job.payload, "nodes": [{**job.payload["nodes"][0], "candidate_nodes": [b.id]}]}  # candidato desfasado
    session.commit()
    result = send(client, job_id, link_result((a.id, "link", [parent_ref(node_id=b.id)])))
    session.expire_all()
    assert b.id in result["refused"] and session.get(NodeEdge, (b.id, a.id, "requires")) is None
    assert session.get(Node, a.id).draft["parents"] == "root"


def test_link_parents_can_be_disabled(client, session, settings, doc):
    from flashback_core.services import links
    chunk = chunk_with(doc, "BFS recorre")
    active_node(session, doc, chunk, "Visitados", "BFS marca los vértices visitados para no repetirlos.")
    session.commit()
    off = settings.model_copy(update={"graph_link_parents": False})
    assert "link_jobs" not in links.maybe_consolidate(session, off) and not jobs_of(session, "link_parents")
    assert links.maybe_consolidate(session, settings)["link_jobs"]


def test_hybrid_retrieval_without_vectors_ranks_by_text_and_heading(session, doc):
    from flashback_core.services import retrieval
    chunks = list(doc.chunks)
    bfs = chunk_with(doc, "BFS recorre")
    top = retrieval.rank_chunks(session, chunks, "recorrido BFS por niveles con una cola", None, 3)
    assert bfs in top
    nodes = [Node(name="DFS", claim="Explora en profundidad con una pila."), Node(name="BFS", claim="Recorre por niveles con una cola.")]
    assert retrieval.rank_nodes(session, nodes, "niveles cola", None, 1)[0].name == "BFS"
