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
    for control in ("data-gmap-study", "data-gmap-layout", "data-gmap-level-from", "data-gmap-reset", "data-gmap-status"):
        assert control in page.text
    assert re.search(r'/ui/static/graph_map\.js\?v=[0-9a-f]{10}"', page.text)   # versionado: el navegador no reutiliza un JS viejo
    body = client.get("/ui/graph/map.json")
    assert body.status_code == 200 and body.headers["cache-control"] == "no-store" and len(body.json()["nodes"]) == 3
    assert client.get("/ui/static/graph_map.js").status_code == 200


# ---------------------------------------------------------------------------------------------------------------------
# Niveles de jerarquía y estado de estudio
# ---------------------------------------------------------------------------------------------------------------------

def test_hierarchy_levels_are_longest_path_from_the_foundations_and_survive_cycles():
    from flashback_core.services.graph_map import hierarchy_levels
    # a → b → d, a → c → d, e aislado: d necesita b y c, que necesitan a
    levels = hierarchy_levels(list("abcde"), [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")])
    assert levels == {"a": 0, "b": 1, "c": 1, "d": 2, "e": 0}
    assert hierarchy_levels(list("abc"), [("a", "c"), ("b", "c"), ("a", "b")])["c"] == 2   # gana el camino más largo
    cyclic = hierarchy_levels(list("abcd"), [("a", "b"), ("b", "c"), ("c", "b"), ("c", "d")])  # b ↔ c es un ciclo
    assert set(cyclic) == set("abcd") and cyclic["a"] == 0 and cyclic["d"] > cyclic["a"]


def test_map_reports_level_and_study_state_of_each_concept(session):
    from datetime import timedelta
    from tests.test_graph_unlock import NOW, PAST, course, node
    owner = course(session)
    root, q_root = node(session, owner, 1, "Raíz", new=False, unlocked_at=PAST, last_correct=True, reps=3, lapses=1, due=PAST)
    mid, q_mid = node(session, owner, 2, "Medio", parents=[root], new=False, reps=2, lapses=2, last_correct=False,
                      last_review=(NOW - timedelta(hours=1)).replace(tzinfo=None))
    leaf, q_leaf = node(session, owner, 3, "Hoja", parents=[mid])
    free, q_free = node(session, owner, 4, "Libre")
    stub, _ = node(session, owner, 5, "Pendiente", status="stub", question=False)
    off, _ = node(session, owner, 6, "Retirada", qstatus="retired")
    data = graph_map(session)
    by = {n["name"]: n for n in data["nodes"]}
    assert {name: n["level"] for name, n in by.items()} == {"Raíz": 0, "Medio": 1, "Hoja": 2, "Libre": 0, "Pendiente": 0, "Retirada": 0}
    assert data["levels"] == 3
    assert by["Raíz"]["study"]["status"] == "unlocked" and by["Raíz"]["study"]["reps"] == 3 and by["Raíz"]["study"]["unlocked_at"].endswith("Z")
    assert by["Medio"]["study"]["status"] == "learning" and by["Medio"]["study"]["last_correct"] is False and by["Medio"]["study"]["lapses"] == 2
    assert by["Hoja"]["study"]["status"] == "blocked"        # nueva, y su prerrequisito aún no se ha acertado
    assert by["Libre"]["study"]["status"] == "available"     # nueva sin prerrequisitos
    assert by["Pendiente"]["study"] == {"status": "none"} and by["Retirada"]["study"] == {"status": "none"}   # sin pregunta activa
    q_mid.state.unlocked_at = PAST
    session.commit()
    after = {n["name"]: n["study"]["status"] for n in graph_map(session)["nodes"]}
    assert after["Medio"] == "unlocked" and after["Hoja"] == "available"   # al acertar el padre, el hijo queda disponible
