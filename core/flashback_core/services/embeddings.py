"""Embeddings como servicio HTTP local y diferible (D20, N26, C3).

El Core nunca carga modelos: llama a un servidor local junto a él (Ollama o
`llama-server --embedding` en CPU). `EmbeddingBackend.embed(textos) -> vectores`
es la interfaz; un adaptador traduce al formato elegido en EMBEDDING_API.
Si el servicio no responde devuelve None y la vectorización queda pendiente
(`embedded_at` NULL); la recepción de resultados nunca se bloquea por ello.
Los embeddings solo proponen candidatos (dedup, búsqueda en referencias): nunca
deciden por sí solos.
"""

import math
from typing import Protocol

import httpx

from ..config import Settings


class EmbeddingBackend(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OllamaBackend:
    """Formato Ollama: POST /api/embed {model, input} → {embeddings}."""

    def __init__(self, base_url: str, model: str, timeout: float):
        self.url, self.model, self.timeout = f"{base_url.rstrip('/')}/api/embed", model, timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = httpx.post(self.url, json={"model": self.model, "input": texts}, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()["embeddings"]


class OpenAIBackend:
    """Formato OpenAI: POST /v1/embeddings {model, input} → {data:[{index, embedding}]}."""

    def __init__(self, base_url: str, model: str, timeout: float):
        base = base_url.rstrip("/")
        self.url = f"{base}/embeddings" if base.endswith("/v1") else f"{base}/v1/embeddings"
        self.model, self.timeout = model, timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = httpx.post(self.url, json={"model": self.model, "input": texts}, timeout=self.timeout)
        resp.raise_for_status()
        data = sorted(resp.json()["data"], key=lambda row: row["index"])
        return [row["embedding"] for row in data]


BACKENDS = {"ollama": OllamaBackend, "openai": OpenAIBackend}


class EmbeddingClient:
    """Fachada: aplica prefijos de tarea, valida dimensión y convierte los fallos en None."""

    def __init__(self, settings: Settings, backend: EmbeddingBackend | None = None):
        self.model = settings.embedding_model
        self.dim = settings.embedding_dim
        self.prefixes = {"document": settings.embedding_prefix_document, "query": settings.embedding_prefix_query}
        self.backend = backend or BACKENDS[settings.embedding_api](
            settings.embedding_base_url, settings.embedding_model, settings.embedding_timeout_s)

    def embed(self, texts: list[str], kind: str = "document") -> list[list[float]] | None:
        """None si el servicio está apagado o responde mal: vectorización diferida."""
        if not texts:
            return []
        prefix = self.prefixes[kind]
        try:
            vectors = self.backend.embed([prefix + t for t in texts])
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                return None
            for vector in vectors:
                if (not isinstance(vector, list) or len(vector) != self.dim
                        or any(type(value) not in (int, float) or not math.isfinite(value) for value in vector)
                        or not any(vector)):
                    return None
            return vectors
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return None
