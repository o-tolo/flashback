from fastapi import FastAPI

from .config import Settings, get_settings
from .db import make_engine, make_session_factory
from .routers import courses, integrity, jobs, judges, reviews
from .scheduler.fsrs import FSRSScheduler
from .security import DeviceAuthMiddleware
from .services.embeddings import EmbeddingClient


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings)

    app = FastAPI(title="Bitácora Core")
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.embedder = EmbeddingClient(settings)
    app.state.scheduler = FSRSScheduler()

    app.add_middleware(DeviceAuthMiddleware, devices_path=settings.devices_path)
    app.include_router(jobs.router)
    app.include_router(reviews.router)
    app.include_router(courses.router)
    app.include_router(integrity.router)
    app.include_router(judges.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


app = create_app()
