## @file deps.py
# @brief Dependencias HTTP que resuelven configuración y servicios de la instancia actual.

from fastapi import Request
from sqlalchemy.orm import Session

from .config import Settings
from .scheduler.base import Scheduler
from .services.embeddings import EmbeddingClient


## @brief Cede una sesión aislada durante una petición.
# @details Obtiene session_factory desde app.state y cierra la sesión al terminar la petición.
# @param request Petición que aporta la factoría de sesiones de esta aplicación.
# @return Generador que cede una Session y ejecuta su cierre al finalizar la dependencia.
def get_session(request: Request):
    # Abrimos una sesión para la petición y la cerramos en finally, incluso si falla la ruta.
    factory = request.app.state.session_factory
    session: Session = factory()
    try:
        yield session
    finally:
        session.close()


## @brief Resuelve la configuración asociada a la aplicación de la petición.
# @details Recupera app.state.settings para utilizar la configuración de esta instancia.
# @param request Petición cuya configuración se consulta.
# @return Objeto Settings compartido por esta aplicación.
def get_settings(request: Request) -> Settings:
    return request.app.state.settings


## @brief Resuelve el adaptador de embeddings de esta instancia.
# @details Recupera el adaptador de app.state; las pruebas pueden sustituirlo por uno simulado.
# @param request Petición que aporta el adaptador remoto de esta aplicación.
# @return Adaptador EmbeddingClient o doble compatible.
def get_embedder(request: Request) -> EmbeddingClient:
    return request.app.state.embedder


## @brief Resuelve la autoridad de planificación compartida por el Core.
# @details Recupera el mismo planificador que utilizan las reseñas y la selección diaria.
# @param request Petición que aporta el planificador de esta instancia.
# @return Implementación de Scheduler de esta aplicación.
def get_scheduler(request: Request) -> Scheduler:
    return request.app.state.scheduler
