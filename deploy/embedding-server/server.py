"""Servidor local de embeddings con formato OpenAI (`POST /v1/embeddings`).

Sirve `google/embeddinggemma-2` (768 dimensiones, texto) para el Core. El Core aplica
los prefijos de tarea (EMBEDDING_PREFIX_DOCUMENT / EMBEDDING_PREFIX_QUERY); este
servidor no añade ninguno. Se ejecuta en CPU en float32: el modelo no admite float16.

    python server.py --port 11435
"""

import argparse
import logging

import torch
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel
from sentence_transformers import SentenceTransformer

MODEL_NAME = "google/embeddinggemma-2"


class EmbeddingRequest(BaseModel):
    model: str = MODEL_NAME
    input: str | list[str]


def create_app(model_name: str = MODEL_NAME) -> FastAPI:
    logging.info("cargando %s (solo texto, float32)", model_name)
    model = SentenceTransformer(model_name, model_kwargs={"torch_dtype": torch.float32},
                                config_kwargs={"vision_config": None, "audio_config": None})
    app = FastAPI(title="flashback-embedding-server")

    @app.get("/health")
    def health():
        return {"status": "ok", "model": model_name, "dim": model.get_sentence_embedding_dimension()}

    @app.post("/v1/embeddings")
    def embeddings(body: EmbeddingRequest):
        texts = [body.input] if isinstance(body.input, str) else body.input
        vectors = model.encode(texts, normalize_embeddings=True, convert_to_numpy=True, batch_size=16)
        return {"object": "list", "model": model_name,
                "data": [{"object": "embedding", "index": i, "embedding": vector.tolist()}
                         for i, vector in enumerate(vectors)]}

    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11435)
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port)
