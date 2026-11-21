"""Mapa visual del grafo (`/ui/graph/map`): datos de nodos legibles y aristas de prerrequisito."""
import re

from flashback_core.models import Node, NodeEdge, Question
from flashback_core.services.graph_map import graph_map
from tests.helpers import question_for, setup_document


def seed(client, session, settings):
    doc = setup_document(client, session, settings)
    chunk = doc.chunks[0]
    a = Node(name="Grafo", claim="Un grafo es un conjunto de vértices y aristas.", semantic_type="definition", status="active", course_id=doc.course_id, chunk_id=chunk.id)
    b = Node(name="BFS", claim="Recorre por niveles.", semantic_type="procedure", status="active", course_id=doc.course_id, chunk_id=chunk.id)
    stub = Node(name="Cola", status="stub", course_id=doc.course_id)
    gone = Node(name="Repetido", claim="x", status="duplicate", course_id=doc.course_id)
    session.add_all([a, b, stub, gone])
    session.flush()
    session.add_all([NodeEdge(parent_id=a.id, child_id=b.id, type="requires"), NodeEdge(parent_id=stub.id, child_id=b.id, type="requires"),
                     NodeEdge(parent_id=gone.id, child_id=b.id, type="requires")])
    question = question_for(session, doc, chunk)
    question.node_id = b.id
    session.commit()
    return a, b, stub, question


def test_graph_map_data(client, session, settings):
    a, b, stub, question = seed(client, session, settings)
    data = graph_map(session)
    names = {n["name"]: n for n in data["nodes"]}
    assert set(names) == {"Grafo", "BFS", "Cola"}                      # el duplicado no se dibuja
    assert names["BFS"]["claim"] == "Recorre por niveles." and names["BFS"]["course"] in data["courses"]
    assert names["BFS"]["question"] == {"id": question.id, "status": question.status} and names["Grafo"]["question"] is None
    assert {(e["s"], e["t"]) for e in data["edges"]} == {(a.id, b.id), (stub.id, b.id)}   # del prerrequisito al concepto que lo necesita


def test_graph_map_page_and_json(client, session, settings):
    seed(client, session, settings)
    assert client.get("/ui/graph/map", follow_redirects=False).status_code == 303   # exige sesión
    assert client.get("/ui/graph/map.json", follow_redirects=False).status_code == 303
    login = client.get("/ui/login")
    client.post("/ui/login", data={"csrf": re.search(r'name="csrf" value="([^"]+)"', login.text).group(1), "token": "tok-admin"})
    page = client.get("/ui/graph/map")
    assert page.status_code == 200 and "data-graph-map" in page.text and "Mapa del grafo" in page.text
    body = client.get("/ui/graph/map.json")
    assert body.status_code == 200 and body.headers["cache-control"] == "no-store" and len(body.json()["nodes"]) == 3
    assert client.get("/ui/static/graph_map.js").status_code == 200
