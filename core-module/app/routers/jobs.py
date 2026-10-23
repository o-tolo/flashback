## @file jobs.py
# @brief Contrato HTTP Core–Worker para claim, heartbeat, release y entrega de resultados.

"""Contrato Core ↔ Worker (sección 1.6): claim, heartbeat, release, result."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_session, get_settings
from ..models import Job, utcnow
from ..security import require_role
from ..services import jobs as job_service
from ..services.embeddings import EmbeddingClient
from ..services.results import ResultConflictError, ResultValidationError, process_result

## @brief Router /jobs permitido a worker y admin; concentra el contrato pull sin exponer operaciones de
# catálogo.
router = APIRouter(
    prefix="/jobs", tags=["jobs"], dependencies=[Depends(require_role("worker"))]
)


## @brief Identifica al worker que reclama trabajo.
# @details La identidad textual debe contener algún carácter no vacío y medir entre 1 y 120 caracteres; el
# servicio la usa como dueño del lease.
class ClaimRequest(BaseModel):
    # worker_id identifica al dueño del lease; debe contener texto y se conserva en heartbeat/release/result.
    ## @brief Identificador de 1–120 caracteres con contenido no vacío, que quedará registrado como dueño del
    # claim.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Identifica al dueño al renovar o liberar una reserva.
# @details Comparte la validación de worker_id con claim para mantener el mismo contrato en todas las
# operaciones de lease.
class WorkerRequest(BaseModel):
    ## @brief Worker que debe coincidir con claimed_by para heartbeat o release.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Transporta la identidad del autor y el resultado específico del trabajo.
# @details El sobre solo exige un objeto result; process_result valida el contenido según el tipo de job antes
# de confirmar cualquier efecto.
class ResultRequest(BaseModel):
    # result mantiene el sobre genérico; cada tipo de trabajo valida su estructura antes de confirmar efectos.
    ## @brief Worker que entrega el resultado y queda registrado al marcar done, aunque el lease haya vencido.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")
    ## @brief Objeto JSON: preguntas, veredicto o Markdown según el tipo de trabajo persistido.
    result: dict


## @brief Construye el snapshot de trabajo que recibe el worker.
# @details Incluye identidad, tipo, procedencia, payload, prioridad, intentos y vencimiento. lease_expires_at
# mantiene el formato histórico UTC sin offset para compatibilidad.
# @param job Trabajo persistido cuyo tipo, origen y payload determinan el contrato que se aplica.
# @return Diccionario del contrato worker, sin campos internos de error o auditoría.
def serialize_job(job: Job) -> dict:
    # payload contiene el snapshot entregado al worker; attempts y lease_expires_at permiten gestionar su reserva.
    # La fecha de lease conserva el formato histórico UTC sin offset por compatibilidad con workers existentes.
    return {
        "id": job.id,
        "type": job.type,
        "course_id": job.course_id,
        "chunk_id": job.chunk_id,
        "payload": job.payload,
        "priority": job.priority,
        "attempts": job.attempts,
        "lease_expires_at": job.lease_expires_at.isoformat()
        if job.lease_expires_at
        else None,
    }


## @brief Entrega y reserva el siguiente trabajo disponible para el worker.
# @details La selección atómica y recuperación de leases se resuelven en el servicio de cola; esta ruta no
# ejecuta inferencia ni cambia el contrato del payload.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Objeto job con snapshot reservado, o job=null si la cola no tiene pendientes.
@router.post("/claim")
def claim(
    body: ClaimRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    # El servicio reserva atómicamente y devuelve job=null si no hay pendientes, permitiendo polling del worker.
    job = job_service.claim(session, body.worker_id, settings)
    if job is None:
        return {"job": None}
    return {"job": serialize_job(job)}


## @brief Renueva la reserva de un trabajo que sigue perteneciendo al worker.
# @details Solo procede si existe, está claimed y coincide claimed_by. Devuelve el nuevo vencimiento
# confirmado por el servicio.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Objeto lease_expires_at en el formato histórico del worker.
# @exception HTTPException 409 si no existe una reserva compatible con ese worker.
@router.post("/{job_id}/heartbeat")
def heartbeat(
    job_id: int,
    body: WorkerRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    job = job_service.heartbeat(session, job_id, body.worker_id, settings)
    if job is None:
        raise HTTPException(409, "trabajo no reclamado por este worker o inexistente")
    return {"lease_expires_at": job.lease_expires_at.isoformat()}


## @brief Devuelve un trabajo reservado a pending sin consumir un intento.
# @details El servicio contrasta el dueño, elimina lease/claimed_by y compensa la reclamación; no borra el
# payload ni el trabajo.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto status y attempts después de liberar.
# @exception HTTPException 409 si el trabajo no está reservado por ese worker.
@router.post("/{job_id}/release")
def release(
    job_id: int,
    body: WorkerRequest,
    session: Session = Depends(get_session),
):
    job = job_service.release(session, job_id, body.worker_id)
    if job is None:
        raise HTTPException(409, "trabajo no reclamado por este worker o inexistente")
    return {"status": job.status, "attempts": job.attempts}


## @brief Valida y aplica el resultado de un worker dentro de una única escritura.
# @details Bloquea SQLite antes de leer el job. Done repetido es no-op; un origen invalidado se rechaza.
# Conflictos de versión revierten efectos e invalidan el job; contenido inválido deja failed para admitir una
# corrección posterior.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param embedder Adaptador remoto de embeddings; devuelve None cuando la vectorización debe aplazarse.
# @return Objeto status=done con outcome del pipeline, o status=already_done.
# @exception HTTPException 404 si el trabajo no existe.
# @exception HTTPException 409 si el origen o snapshot ya no pueden aplicarse.
# @exception HTTPException 422 si el contenido incumple el contrato del tipo de trabajo.
# @note Un lease tardío se acepta si el resultado sigue siendo válido; el commit confirma conjuntamente
# efectos y job done.
@router.post("/{job_id}/result")
def result(
    job_id: int,
    body: ResultRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    # Un único bloqueo/commit incluye efectos y estado done; el lease caducado por sí solo no rechaza una entrega.
    session.execute(text("BEGIN IMMEDIATE"))
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "trabajo inexistente")
    if job.status == "done":
        return {"status": "already_done"}  # resultado tardío duplicado: no-op
    if job.invalidated_at is not None:
        raise HTTPException(409, "origen del trabajo retirado o modificado; resultado no aplicable")
    try:
        outcome = process_result(session, job, body.result, settings, embedder)
    except ResultConflictError as exc:
        # Un snapshot obsoleto invalida el job; primero se revierten sus efectos y después se conserva el diagnóstico.
        session.rollback()
        job = session.get(Job, job_id)
        job.status, job.invalidated_at = "failed", utcnow()
        job.lease_expires_at, job.error = None, str(exc)
        session.commit()
        raise HTTPException(409, str(exc)) from exc
    except ResultValidationError as exc:
        # El contenido inválido deja failed sin invalidated_at: un resultado corregido puede reintentarse en ese job.
        session.rollback()
        job = session.get(Job, job_id)
        job.status = "failed"
        job.lease_expires_at = None
        job.error = f"resultado inválido: {exc}"
        session.commit()
        raise HTTPException(422, str(exc))
    job_service.accept_result(session, job_id, body.worker_id)
    session.commit()
    return {"status": "done", "outcome": outcome}
