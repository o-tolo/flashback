import hashlib

import pytest
from fastapi.testclient import TestClient

from flashback_core.config import Settings
from flashback_core.db import init_db
from flashback_core.main import create_app
from flashback_core.services.embeddings import DOCUMENT_PREFIX

TOKENS = {
    "tok-admin": "admin",
    "tok-worker": "worker",
    "tok-review": "review",
    "tok-sync": "sync",
}


class FakeEmbedder:
    """Servicio de embeddings simulado. vectors={} → servicio apagado (None)."""

    def __init__(self):
        self.up = False
        self.vectors: dict[str, list[float]] = {}

    def embed(self, texts, prefix=DOCUMENT_PREFIX):
        if not self.up:
            return None
        out = []
        for t in texts:
            if t in self.vectors:
                out.append(self.vectors[t])
            else:
                digest = hashlib.sha256(t.encode()).digest()
                out.append([b / 255.0 for b in digest[:32]] + [0.0] * 992)
        return out


@pytest.fixture
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "data")
    s.data_dir.mkdir(parents=True)
    s.devices_path.write_text(
        "\n".join(f"{token} {role}" for token, role in TOKENS.items()) + "\n"
    )
    return s


@pytest.fixture
def embedder():
    return FakeEmbedder()


@pytest.fixture
def app(settings, embedder):
    application = create_app(settings)
    init_db(application.state.engine, settings)
    application.state.embedder = embedder
    return application


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def session(app):
    with app.state.session_factory() as s:
        yield s


def headers(role: str) -> dict[str, str]:
    token = next(t for t, r in TOKENS.items() if r == role)
    return {"X-Device-Token": token}


def make_course(client) -> dict:
    resp = client.post(
        "/courses",
        json={"slug": "grafos", "name": "Grafos", "tags": ["cs"]},
        headers=headers("admin"),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


NOTES_MD = """# Grafos

## Definiciones

Un grafo es un par G = (V, E) donde V es un conjunto de vértices y E un
conjunto de aristas. Un grafo dirigido tiene aristas ordenadas. El grado de
un vértice es el número de aristas incidentes. Un camino es una secuencia de
vértices conectados por aristas. Un ciclo es un camino cerrado. Un grafo
conexo tiene camino entre todo par de vértices. Un árbol es un grafo conexo
sin ciclos. El número de aristas de un árbol con n vértices es n-1 siempre.
Un bosque es una unión disjunta de árboles. Un grafo completo tiene todas
las aristas posibles entre sus vértices. La densidad mide la fracción de
aristas presentes frente al máximo teórico posible del grafo completo.

## Recorridos

### BFS

BFS recorre el grafo por niveles usando una cola FIFO. Marca los vértices
visitados para no repetir. Su complejidad es O(V + E) en listas de
adyacencia. Sirve para caminos mínimos en grafos sin pesos. El algoritmo de
Edmonds-Karp usa BFS para flujo máximo. BFS también detecta bipartición.
Es iterativo, no recursivo, y consume memoria proporcional al ancho. En
grafos implícitos enormes, como espacios de estados de puzzles, BFS
bidireccional reduce drásticamente el número de nodos expandidos desde ambos
extremos de la búsqueda hasta encontrarse en algún vértice intermedio. En
redes de ordenadores, el descubrimiento de vecinos y ciertos protocolos de
enrutamiento por difusión se modelan de forma natural como un BFS.

### DFS

DFS explora en profundidad usando una pila o recursión. Detecta ciclos con
tres colores. La ordenación topológica es un DFS inverso por tiempo de
finalización. Los puentes y puntos de articulación se calculan con DFS y
valores low. Su complejidad también es O(V + E). Tarjan usa DFS para
componentes fuertemente conexas. Es natural implementarlo recursivo. En
backtracking, DFS poda ramas inviables temprano. La numeración pre y post
de un DFS clasifica aristas en árbol, retroceso, avance y cruce, lo cual es
base de muchos algoritmos clásicos de grafos dirigidos y no dirigidos. El
problema de los puentes de Königsberg y los recorridos eulerianos también se
resuelven con variantes de exploración en profundidad sobre el multigrafo.
"""
