from fastapi import Request
from sqlalchemy.orm import Session

from .config import Settings
from .scheduler.base import Scheduler
from .services.embeddings import EmbeddingClient


def get_session(request: Request):
    factory = request.app.state.session_factory
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_embedder(request: Request) -> EmbeddingClient:
    return request.app.state.embedder


def get_scheduler(request: Request) -> Scheduler:
    return request.app.state.scheduler
