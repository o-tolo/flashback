"""Embeddings como servicio HTTP remoto y diferible (decisión 20).

El Core nunca carga modelos: solo llama a EMBEDDING_BASE_URL (API Ollama).
Si el servicio no responde, devuelve None y la vectorización queda pendiente
(`embedded_at` NULL); un reintento perezoso la completa cuando vuelva.
Prefijos del adaptador text-matching del modelo: `Document:` para pasajes y
dedup (similitud simétrica), `Query:` para la futura búsqueda semántica.
"""

import httpx
import math

from ..config import Settings

DOCUMENT_PREFIX = "Document: "
QUERY_PREFIX = "Query: "


class EmbeddingClient:
    def __init__(self, settings: Settings):
        self.base_url = settings.embedding_base_url.rstrip("/")
        self.model = settings.embedding_model
        self.timeout = settings.embedding_timeout_s
        self.dim = settings.embedding_dim

    def embed(self, texts: list[str], prefix: str = DOCUMENT_PREFIX) -> list[list[float]] | None:
        """None si el servicio está apagado o responde mal: vectorización diferida."""
        if not texts:
            return []
        try:
            resp = httpx.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": [prefix + t for t in texts]},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            vectors = resp.json()["embeddings"]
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
