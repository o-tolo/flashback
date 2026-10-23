## @file deps.py
# @brief Dependencias HTTP que resuelven configuración y servicios de la instancia actual.

from fastapi import Request
from sqlalchemy.orm import Session

from .config import Settings
from .scheduler.base import Scheduler
from .services.embeddings import EmbeddingClient


## @brief Cede una sesión aislada durante una petición.
# @details Obtiene la factoría desde app.state, crea la sesión y la cierra en finally. Los servicios deciden
# sus commits; al cerrar se liberan recursos y cambios no confirmados.
# @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
# @return Generador que cede una Session y ejecuta su cierre al finalizar la dependencia.
def get_session(request: Request):
    # Cada petición obtiene su propia sesión; los servicios deciden qué cambios confirmar.
    # El finally libera conexiones y revierte cualquier transacción pendiente incluso si falla la ruta.
    factory = request.app.state.session_factory
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()


## @brief Resuelve la configuración asociada a la aplicación de la petición.
# @details Usa app.state en lugar de reconstruir Settings, permitiendo varios DATA_DIR y configuraciones de
# prueba sin mezclar instancias.
# @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
# @return Objeto Settings compartido por esta aplicación.
def get_settings(request: Request) -> Settings:
    # Se reutiliza la configuración de esta aplicación para permitir instancias y pruebas aisladas.
    return request.app.state.settings


## @brief Resuelve el adaptador de embeddings de esta instancia.
# @details No carga modelos ni hace llamadas remotas. El objeto de app.state puede sustituirse por un doble
# para probar fallos de red o el servicio apagado.
# @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
# @return Adaptador EmbeddingClient o doble compatible.
def get_embedder(request: Request) -> EmbeddingClient:
    # El adaptador remoto se puede sustituir en app.state sin cambiar los consumidores ni cargar modelos.
    return request.app.state.embedder


## @brief Resuelve la autoridad de planificación compartida por el Core.
# @details Devuelve la implementación de Scheduler configurada en app.state; las reseñas y los planes utilizan
# así la misma versión de reglas.
# @param request Petición FastAPI que proporciona identidad validada y recursos mediante app.state.
# @return Implementación de Scheduler de esta aplicación.
def get_scheduler(request: Request) -> Scheduler:
    # Todas las rutas comparten la misma autoridad FSRS a través de su interfaz intercambiable.
    return request.app.state.scheduler
