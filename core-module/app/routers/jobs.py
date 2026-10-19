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

router = APIRouter(
    prefix="/jobs", tags=["jobs"], dependencies=[Depends(require_role("worker"))]
)


class ClaimRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


class WorkerRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")


class ResultRequest(BaseModel):
    worker_id: str = Field(min_length=1, max_length=120, pattern=r"\S")
    result: dict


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


@router.post("/{job_id}/result")
def result(
    job_id: int,
    body: ResultRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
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
        session.rollback()
        job = session.get(Job, job_id)
        job.status, job.invalidated_at = "failed", utcnow()
        job.lease_expires_at, job.error = None, str(exc)
        session.commit()
        raise HTTPException(409, str(exc)) from exc
    except ResultValidationError as exc:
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
