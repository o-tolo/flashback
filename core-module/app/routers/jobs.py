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
# @details worker_id identifica al dueño de la reserva y debe contener texto entre 1 y 120 caracteres.
class ClaimRequest(BaseModel):
    ## @brief Identificador de 1–120 caracteres con contenido no vacío, que quedará registrado como dueño del
    # claim.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Identifica al dueño al renovar o liberar una reserva.
# @details worker_id debe coincidir con el dueño guardado para renovar o liberar el trabajo.
class WorkerRequest(BaseModel):
    ## @brief Worker que debe coincidir con claimed_by para heartbeat o release.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Transporta la identidad del autor y el resultado específico del trabajo.
# @details Incluye worker_id y result; el pipeline valida result según el tipo de trabajo.
class ResultRequest(BaseModel):
    ## @brief Worker que entrega el resultado y queda registrado al marcar done, aunque el lease haya vencido.
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")
    ## @brief Objeto JSON: preguntas, veredicto o Markdown según el tipo de trabajo persistido.
    result: dict


## @brief Construye el snapshot de trabajo que recibe el worker.
# @details Incluye payload, prioridad, intentos y vencimiento. Conserva la fecha UTC sin offset del contrato
# worker.
# @param job Trabajo reservado que se envía al worker.
# @return Diccionario del contrato worker, sin campos internos de error o auditoría.
def serialize_job(job: Job) -> dict:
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
# @details Solicita la siguiente reserva al servicio de cola; si no hay pendientes, devuelve job=null.
# @param body worker_id que recibirá la reserva.
# @param session Sesión con la que el servicio reserva y confirma el trabajo.
# @param settings Duración del lease y máximo de intentos.
# @return Objeto job con snapshot reservado, o job=null si la cola no tiene pendientes.
@router.post("/claim")
def claim(
    body: ClaimRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    job = job_service.claim(session, body.worker_id, settings)
    if job is None:
        return {"job": None}
    return {"job": serialize_job(job)}


## @brief Renueva la reserva de un trabajo que sigue perteneciendo al worker.
# @details Renueva el trabajo si sigue claimed por el worker indicado.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body worker_id que solicita la renovación.
# @param session Sesión para comprobar y renovar la reserva del worker.
# @param settings Minutos que se añaden al vencimiento.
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
# @details Libera el trabajo del worker indicado y devuelve el intento consumido al reclamar.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body worker_id que devuelve su reserva.
# @param session Sesión para devolver a pending el trabajo reservado.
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
# @details Comprueba el trabajo y aplica su resultado. Los conflictos invalidan el job; un contenido inválido
# queda como failed y admite corrección.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param body worker_id y resultado JSON que se quiere aplicar.
# @param session Sesión que confirma o revierte el resultado y los cambios del job.
# @param settings Límites de contenido, bandas de dedup y rutas de proyección.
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
    # Reservamos la escritura para aplicar el resultado y marcar done en la misma transacción.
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
        # Revertimos los efectos y guardamos el motivo de invalidación del trabajo.
        session.rollback()
        job = session.get(Job, job_id)
        job.status, job.invalidated_at = "failed", utcnow()
        job.lease_expires_at, job.error = None, str(exc)
        session.commit()
        raise HTTPException(409, str(exc)) from exc
    except ResultValidationError as exc:
        # Registramos el error como failed para admitir después un resultado corregido.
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
