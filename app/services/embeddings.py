"""Embeddings como servicio HTTP remoto y diferible (decisión 20).

El Core nunca carga modelos: solo llama a EMBEDDING_BASE_URL (API Ollama).
Si el servicio no responde, devuelve None y la vectorización queda pendiente
(`embedded_at` NULL); un reintento perezoso la completa cuando vuelva.
Prefijos del adaptador text-matching del modelo: `Document:` para pasajes y
dedup (similitud simétrica), `Query:` para la futura búsqueda semántica.
"""

import httpx

from ..config import Settings

DOCUMENT_PREFIX = "Document: "
QUERY_PREFIX = "Query: "


class EmbeddingClient:
    def __init__(self, settings: Settings):
        self.base_url = settings.embedding_base_url.rstrip("/")
        self.model = settings.embedding_model
        self.timeout = settings.embedding_timeout_s

    def embed(self, texts: list[str], prefix: str = DOCUMENT_PREFIX) -> list[list[float]] | None:
        """None si el servicio está apagado o responde mal: vectorización diferida."""
        try:
            resp = httpx.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": [prefix + t for t in texts]},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError):
            return None
