## @file embeddings.py
# @brief Adaptador HTTP remoto de embeddings que permite operar con el servicio apagado.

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

## @brief Prefijo Document: utilizado por el adaptador del modelo para textos y comparación simétrica.
DOCUMENT_PREFIX = "Document: "
## @brief Prefijo Query: reservado para entradas de búsqueda semántica compatibles con el modelo remoto.
QUERY_PREFIX = "Query: "


## @brief Cliente de embeddings sin inferencia local.
# @details Valida la frontera remota antes de entregar vectores a vec0 y expresa fallos recuperables como None
# para permitir reintentos explícitos.
class EmbeddingClient:
    ## @brief Conserva la dirección, modelo, timeout y dimensión del servicio remoto.
    # @details Normaliza la barra final de base_url y no abre conexiones ni carga modelos durante la
    # construcción del objeto.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o
    # repaso.
    # @return None; inicializa el adaptador.
    def __init__(self, settings: Settings):
        # base_url/model eligen el servicio remoto; timeout se mide en segundos y dim debe coincidir con vec0.
        ## @brief URL normalizada del servicio remoto; embed añade /api/embed para cada lote.
        self.base_url = settings.embedding_base_url.rstrip("/")
        ## @brief Identificador del modelo remoto que debe producir vectores compatibles con los persistidos.
        self.model = settings.embedding_model
        ## @brief Timeout HTTP en segundos; una espera agotada devuelve None para diferir la vectorización.
        self.timeout = settings.embedding_timeout_s
        ## @brief Dimensión esperada de todos los vectores del lote, igual a la configurada al crear vec0.
        self.dim = settings.embedding_dim

    ## @brief Solicita un vector por texto con el contrato HTTP de /api/embed.
    # @details Añade prefix a cada entrada, comprueba HTTP y valida cantidad, dimensión, tipos numéricos
    # finitos y vector no nulo. Una entrada vacía devuelve [] sin red; fallos de red o formato devuelven None.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param texts Textos que deben vectorizarse en una única petición remota.
    # @param prefix Prefijo semántico del modelo: DOCUMENT_PREFIX para pasajes y dedup, QUERY_PREFIX para
    # consultas.
    # @return Lista de vectores en el mismo orden que texts, [] para lote vacío o None si deben diferirse.
    # @note No convierte indisponibilidad de la GPU en un error obligatorio del flujo de repaso.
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
            # Se exige un vector por texto y dimensión exacta; NaN, infinitos y vector nulo no sirven para coseno.
            # Cualquier respuesta inválida mantiene el contenido pendiente en vez de insertar un índice inconsistente.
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
