from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .db import make_engine, make_session_factory
from .routers import courses, integrity, jobs, judges, reviews, mobile_sync, planning, stats, operations
from .scheduler.fsrs import FSRSScheduler
from .security import DeviceAuthMiddleware
from .services.embeddings import EmbeddingClient
from .services.paths import UnsafePathError


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings)

    app = FastAPI(title="Bitácora Core")
    @app.exception_handler(UnsafePathError)
    def unsafe_path(_request, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    @app.exception_handler(OSError)
    def filesystem_unavailable(_request, _exc):
        return JSONResponse(status_code=503, content={"detail": {"code": "filesystem_unavailable", "retryable": True}})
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
    app.include_router(mobile_sync.router)
    app.include_router(planning.router)
    app.include_router(stats.router)
    app.include_router(operations.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    def authenticated_openapi():
        if app.openapi_schema is None:
            schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
            schema.setdefault("components", {}).setdefault("securitySchemes", {})["DeviceToken"] = {
                "type": "apiKey", "in": "header", "name": "X-Device-Token",
                "description": "Token de devices.conf; el rol limita las operaciones. Admin admite todos los roles.",
            }
            schema["security"] = [{"DeviceToken": []}]
            schema["paths"]["/health"]["get"]["security"] = []
            for path, methods in schema["paths"].items():
                if path == "/health":
                    continue
                for operation in methods.values():
                    if not isinstance(operation, dict) or "responses" not in operation:
                        continue
                    operation["responses"].setdefault("401", {"description": "Token ausente o desconocido"})
                    operation["responses"].setdefault("403", {"description": "Rol insuficiente"})
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = authenticated_openapi

    return app


app = create_app()
