## @file main.py
# @brief Factoría FastAPI que conecta autenticación, rutas, errores y recursos del Core.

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


## @brief Compone una instancia del Core sin migrar ni escanear su almacenamiento.
# @details Usa Settings recibido o su caché de proceso, crea motor y factoría de sesiones, registra
# adaptadores remotos/FSRS y monta los routers. Los recursos se exponen en app.state para las dependencias
# HTTP.
# @param settings Configuración opcional de esta instancia; None usa get_settings().
# @return Aplicación FastAPI lista para servir una base previamente migrada.
# @note El arranque no confirma generación, reescanea Markdown ni ejecuta inferencia local.
def create_app(settings: Settings | None = None) -> FastAPI:
    # La factoría encapsula configuración, motor y servicios por instancia, incluidos los dobles de pruebas.
    # No migra la base ni escanea archivos al arrancar; esas operaciones siguen siendo explícitas.
    settings = settings or get_settings()
    engine = make_engine(settings)

    app = FastAPI(title="Bitácora Core")
    ## @brief Traduce el rechazo de una ruta de almacenamiento a validación HTTP.
    # @details Conserva el motivo de UnsafePathError para que el cliente corrija slug o ruta; no aplica la
    # operación que intentaba acceder al destino.
    # @param _request Petición que originó el error; el handler no utiliza su contenido.
    # @param exc UnsafePathError capturado por FastAPI.
    # @return JSONResponse HTTP 422 con detail textual.
    @app.exception_handler(UnsafePathError)
    def unsafe_path(_request, exc):
        # Las rutas rechazadas por confinamiento son errores de entrada y se exponen como validación HTTP.
        return JSONResponse(status_code=422, content={"detail": str(exc)})
    ## @brief Presenta un fallo de disco como indisponibilidad temporal.
    # @details Devuelve un código estable y retryable=true sin exponer rutas ni texto interno de OSError al
    # cliente.
    # @param _request Petición que originó el error; el handler no utiliza su contenido.
    # @param _exc OSError capturado; su texto no forma parte de la respuesta pública.
    # @return JSONResponse HTTP 503 con code=filesystem_unavailable.
    @app.exception_handler(OSError)
    def filesystem_unavailable(_request, _exc):
        # Un fallo del filesystem se presenta como temporal sin revelar detalles internos de la excepción.
        return JSONResponse(status_code=503, content={"detail": {"code": "filesystem_unavailable", "retryable": True}})
    ## @brief Configuración compartida por esta instancia; las dependencias HTTP la recuperan sin releer el entorno.
    app.state.settings = settings
    # app.state mantiene recursos compartidos; get_session crea sesiones separadas sobre este mismo motor.
    ## @brief Motor SQLite común; sus conexiones físicas aplican WAL, foreign_keys y carga de sqlite-vec.
    app.state.engine = engine
    ## @brief Factoría de sesiones aisladas por petición, con flush explícito y valores conservados tras commit.
    app.state.session_factory = make_session_factory(engine)
    ## @brief Adaptador HTTP remoto sustituible en pruebas; la ausencia de la GPU deja embeddings pendientes.
    app.state.embedder = EmbeddingClient(settings)
    ## @brief Autoridad FSRS propia que comparten recepción de reseñas, replay y selección diaria.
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

    ## @brief Indica que la aplicación responde a peticiones HTTP.
    # @details Es la única ruta pública del middleware y no consulta la base ni verifica disponibilidad del
    # worker o embeddings.
    # @return Diccionario con status=ok.
    @app.get("/health")
    def health():
        return {"status": "ok"}

    ## @brief Genera y cachea un OpenAPI que declara la autenticación real.
    # @details Añade DeviceToken en X-Device-Token, seguridad global, respuestas 401/403 y la excepción
    # pública de health. Las llamadas posteriores devuelven app.openapi_schema sin regenerarlo.
    # @return Diccionario del esquema OpenAPI efectivo.
    def authenticated_openapi():
        # La autenticación vive en middleware: se declara aquí para que OpenAPI describa el contrato efectivo.
        # La caché evita regenerar el esquema; health anula expresamente la seguridad global.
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
            ## @brief Caché del esquema generado con tokens por dispositivo; evita reconstruirlo por petición.
            app.openapi_schema = schema
        return app.openapi_schema

    ## @brief Callback que sustituye la generación estándar por el esquema autenticado descrito en esta factoría.
    app.openapi = authenticated_openapi

    return app


## @brief Instancia ASGI exportada a Uvicorn; se construye con la configuración predeterminada del proceso.
app = create_app()
