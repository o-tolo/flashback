"""Contrato Core ↔ Worker (C1): claim, heartbeat, release, fail, result.

El Worker es el único que inicia la comunicación (pull). El Core solo puede
influir en él con la respuesta a `claim` (compuerta cerrada) y a `heartbeat`
(`cancel_requested`).
"""

import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import begin_write
from ..deps import get_embedder, get_session, get_settings
from ..errors import ApiError
from ..models import NODE_JOB_TYPES, Course, Job, Question, utcnow
from ..security import require_role
from ..services import jobs as job_service
from ..services.embeddings import EmbeddingClient
from ..services.generation import refresh_avoid
from ..services.journal import add_entry, journal_text, project_journal
from ..services.results import (ResultConflictError, ResultValidationError, process_result, validate_output)
from ..services.runs import record_run
from ..services.schemas import output_schema

router = APIRouter(prefix="/jobs", tags=["jobs"], dependencies=[Depends(require_role("worker"))])

WorkerId = Field(min_length=1, max_length=120, pattern=r"\S")


class ClaimRequest(BaseModel):
    worker_id: str = WorkerId
    profiles: list[str] | None = Field(default=None, max_length=10)
    job_types: list[str] | None = Field(default=None, max_length=30)
    capabilities: dict = Field(default_factory=dict)


class Progress(BaseModel):
    phase: str = Field(default="", max_length=60)
    tokens_generated: int = Field(default=0, ge=0)
    tokens_per_s: float = Field(default=0.0, ge=0)


class HeartbeatRequest(BaseModel):
    worker_id: str = WorkerId
    progress: Progress | None = None


class WorkerRequest(BaseModel):
    worker_id: str = WorkerId


class FailRequest(BaseModel):
    worker_id: str = WorkerId
    error_kind: str = Field(min_length=1, max_length=60)
    message: str = Field(default="", max_length=4000)
    retryable: bool = True
    run: dict | None = None


class ResultRequest(BaseModel):
    worker_id: str = WorkerId
    output: dict
    run: dict | None = None


def _iso(value) -> str | None:
    return value.isoformat() + "Z" if value else None


def serialize_job(session: Session, job: Job, settings: Settings) -> dict:
    data = refresh_avoid(session, job, settings) if job.type == "generate_questions" else dict(job.payload)
    if job.type == "node_question":
        from ..services.nodes import node_question_input
        data = node_question_input(session, job)
    if job.type not in ("journal_compact", "verify_flagged", *NODE_JOB_TYPES):  # los nodos no usan el diario: ahorra tokens
        data["journal"] = journal_text(session, job.course_id)
    return {
        "job_id": job.id, "type": job.type, "profile": job.profile, "attempt": job.attempts,
        "course_id": job.course_id, "chunk_id": job.chunk_id,
        "lease_expires_at": _iso(job.lease_expires_at),
        "heartbeat_interval_s": settings.queue_heartbeat_interval_s,
        "input": data, "output_schema": output_schema(job.type, job.payload, settings),
    }


def _touch(request: Request, worker_id: str, **extra) -> None:
    contacts = request.app.state.worker_contacts
    previous = contacts.get(worker_id, {})
    if "profiles" in extra:  # varios hilos del Worker reclaman cada uno con su perfil: se acumulan
        extra["profiles"] = sorted(set(previous.get("profiles", [])) | set(extra["profiles"] or []))
    contacts[worker_id] = {**previous, "at": time.time(), **extra}


def _lease_lost(job_id: int) -> ApiError:
    return ApiError(409, "lease_lost", "trabajo no reclamado por este worker o inexistente", {"job_id": job_id})


@router.post("/claim")
def claim(body: ClaimRequest, request: Request, session: Session = Depends(get_session),
          settings: Settings = Depends(get_settings)):
    _touch(request, body.worker_id, profiles=body.profiles, capabilities=body.capabilities)
    job, reason = job_service.claim(session, body.worker_id, settings, body.profiles, body.job_types)
    if job is None:
        return {"job": None, "reason": reason, "retry_after_s": settings.queue_claim_retry_s}
    return {"job": serialize_job(session, job, settings), "reason": None, "retry_after_s": 0}


@router.post("/{job_id}/heartbeat")
def heartbeat(job_id: int, body: HeartbeatRequest, request: Request, session: Session = Depends(get_session),
              settings: Settings = Depends(get_settings)):
    _touch(request, body.worker_id)
    job = job_service.heartbeat(session, job_id, body.worker_id, settings,
                                body.progress.model_dump() if body.progress else None)
    if job is None:
        raise _lease_lost(job_id)
    return {"lease_expires_at": _iso(job.lease_expires_at), "cancel_requested": bool(job.cancel_requested)}


@router.post("/{job_id}/release")
def release(job_id: int, body: WorkerRequest, session: Session = Depends(get_session),
            settings: Settings = Depends(get_settings)):
    job = job_service.release(session, job_id, body.worker_id, settings)
    if job is None:
        raise _lease_lost(job_id)
    return {"status": job.status, "attempts": job.attempts}


@router.post("/{job_id}/fail")
def fail(job_id: int, body: FailRequest, session: Session = Depends(get_session),
         settings: Settings = Depends(get_settings)):
    begin_write(session)
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != body.worker_id:
        session.rollback()
        raise _lease_lost(job_id)
    outcome = "invalid" if body.error_kind == "invalid_output" else (
        "cancelled" if body.error_kind == "cancelled" else "error")
    record_run(session, job, body.run, outcome, settings, error=f"{body.error_kind}: {body.message}"[:2000])
    session.commit()
    job = job_service.fail(session, job_id, body.worker_id, settings,
                           error_kind=body.error_kind, message=body.message)
    return {"status": job.status, "attempts": job.attempts, "retryable": body.retryable}


@router.post("/{job_id}/result")
def result(job_id: int, body: ResultRequest, request: Request, session: Session = Depends(get_session),
           settings: Settings = Depends(get_settings), embedder: EmbeddingClient = Depends(get_embedder)):
    _touch(request, body.worker_id)
    begin_write(session)
    job = session.get(Job, job_id)
    if job is None:
        session.rollback()
        raise ApiError(404, "job_not_found", "trabajo inexistente", {"job_id": job_id})
    if job.status == "done":
        session.rollback()
        return {"status": "accepted", "duplicate": True}
    if job.invalidated_at is not None:
        session.rollback()
        raise ApiError(409, "job_invalidated", "origen del trabajo retirado o modificado; resultado no aplicable")
    errors = validate_output(job, body.output, settings)
    if errors:
        return _reject(session, job, body, settings, errors)
    run = record_run(session, job, body.run, "ok", settings)
    try:
        outcome = process_result(session, job, body.output, settings, embedder, run)
    except ResultConflictError as exc:
        session.rollback()
        job = session.get(Job, job_id)
        job.status, job.invalidated_at, job.lease_expires_at, job.error = "failed", utcnow(), None, str(exc)
        job_service.settle_failed_questions(session, job, settings, retire=False)
        session.commit()
        raise ApiError(409, "result_conflict", str(exc)) from exc
    except ResultValidationError as exc:
        session.rollback()
        return _reject(session, session.get(Job, job_id), body, settings, exc.errors)
    course_ids = {job.course_id} if job.course_id is not None else set()
    if job.type == "verify_flagged":
        for item in job.payload["questions"]:
            question = session.get(Question, item["id"])
            if question is not None:
                course_ids.add(question.course_id)
    for course_id in course_ids:
        add_entry(session, course_id, job.id, body.output["journal_entry"], settings)
    job_service.accept_result(session, job_id, body.worker_id)
    session.commit()
    for course_id in course_ids:
        course = session.get(Course, course_id)
        if course is not None:
            project_journal(session, course, settings)
    return {"status": "accepted", "outcome": outcome, "run_id": run.id}


def _reject(session: Session, job: Job, body: ResultRequest, settings: Settings, errors: list[str]):
    """Rechazo 422: el trabajo sigue reservado; el Worker decide reintentar o llamar a `fail`."""
    job_id = job.id
    session.rollback()
    begin_write(session)
    record_run(session, session.get(Job, job_id), body.run, "invalid", settings, error="; ".join(errors)[:2000])
    session.commit()
    raise ApiError(422, "invalid_output", "la salida no cumple el contrato", {"errors": errors})
