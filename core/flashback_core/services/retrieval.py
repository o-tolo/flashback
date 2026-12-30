"""Recuperación híbrida para el grafo: candidatos a padre entre los nodos y chunks que probablemente lo definen.

Tres señales que se fusionan por rango (RRF, reciprocal rank fusion):
  - vectores: coseno entre el nodo (ya vectorizado) y los vectores guardados (`vec_nodes`, `vec_chunks`);
  - BM25 (léxico): el modelo de embeddings separa mal conceptos del mismo tema, y el texto exacto de un nombre vale más;
  - encabezado: solapamiento entre la consulta y la última parte del `heading_path` del chunk (solo chunks).

Medido sobre las aristas `requires` de `ia` (docs/CHANGELOG.md): el padre aparece entre los 5 primeros nodos el 82 % de las
veces y su chunk definidor entre los 5 primeros el 69 % (aristas con padre e hijo en chunks distintos). Sirve para generar
candidatos, no para decidir: decide el LLM de `link_parents`.
"""

import math
import re
import unicodedata
from collections import defaultdict

from sqlalchemy import text

_STOP = frozenset("""de del la el los las lo un una unos unas y o a en por con para que se su sus al es son como mas pero
unha uns unhas dos das nos non ou ao aos polo pola polos polas cos coa nas este esta estos estas ese esa esto eso
the of and to in is are for with that this on be as by an or it""".split())
RRF_K = 60


def _fold(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", value.lower()) if not unicodedata.combining(ch))


def tokens(value: str) -> list[str]:
    return [t for t in re.findall(r"\w+", _fold(value)) if len(t) >= 3 and t not in _STOP]


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [tokens(d) for d in docs]
        self.avg = sum(map(len, self.docs)) / max(1, len(self.docs))
        df: dict[str, int] = defaultdict(int)
        for doc in self.docs:
            for token in set(doc):
                df[token] += 1
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = []
        for doc in self.docs:
            counts: dict[str, int] = defaultdict(int)
            for token in doc:
                counts[token] += 1
            self.tf.append(counts)

    def scores(self, query: str) -> list[float]:
        wanted = set(tokens(query))
        out = []
        for counts, doc in zip(self.tf, self.docs):
            score = 0.0
            for token in wanted:
                if token in counts:
                    score += (self.idf.get(token, 0.0) * counts[token] * (self.k1 + 1)
                              / (counts[token] + self.k1 * (1 - self.b + self.b * len(doc) / self.avg)))
            out.append(score)
        return out


def _ranks(scores: list[float]) -> list[int]:
    """Posición (0 = mejor) de cada elemento; los empates se resuelven por orden de índice."""
    order = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
    ranks = [0] * len(scores)
    for position, index in enumerate(order):
        ranks[index] = position
    return ranks


def _fuse(*score_lists: list[float]) -> list[int]:
    """Fusión RRF de varias puntuaciones: devuelve los índices ordenados de mejor a peor."""
    size = len(score_lists[0])
    fused = [0.0] * size
    for scores in score_lists:
        for index, rank in enumerate(_ranks(scores)):
            fused[index] += 1.0 / (RRF_K + rank + 1)
    return sorted(range(size), key=lambda i: (-fused[i], i))


def _heading_scores(query: str, headings: list[str]) -> list[float]:
    wanted = set(tokens(query))
    out = []
    for heading in headings:
        leaf = set(tokens(heading.split(" > ")[-1]))
        out.append(len(wanted & leaf) / len(leaf) if leaf else 0.0)
    return out


def rank_nodes(session, nodes: list, query_text: str, query_vector, top_k: int) -> list:
    """Los `top_k` nodos más cercanos a la consulta (vectores + BM25 sobre nombre y claim)."""
    if not nodes:
        return []
    texts = [f"{n.name}: {n.claim or ''}" for n in nodes]
    signals = [BM25(texts).scores(query_text)]
    if query_vector is not None:
        distance = {row[0]: row[1] for row in session.execute(
            text("SELECT node_id, vec_distance_cosine(embedding, :vec) FROM vec_nodes"), {"vec": query_vector})}
        signals.append([1.0 - distance.get(n.id, 2.0) for n in nodes])
    return [nodes[i] for i in _fuse(*signals)[:top_k]]


def rank_chunks(session, chunks: list, query_text: str, query_vector, top_k: int) -> list:
    """Los `top_k` chunks más cercanos a la consulta (vectores + BM25 + encabezado)."""
    if not chunks:
        return []
    signals = [BM25([f"{c.heading_path}\n{c.content}" for c in chunks]).scores(query_text),
               _heading_scores(query_text, [c.heading_path for c in chunks])]
    if query_vector is not None:
        marks = ",".join(str(int(c.id)) for c in chunks)
        distance = {row[0]: row[1] for row in session.execute(
            text(f"SELECT rowid, vec_distance_cosine(embedding, :vec) FROM vec_chunks WHERE rowid IN ({marks})"),
            {"vec": query_vector})}
        signals.append([1.0 - distance.get(c.id, 2.0) for c in chunks])
    return [chunks[i] for i in _fuse(*signals)[:top_k]]
