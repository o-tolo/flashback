"""Administración de la cola: compuerta, parada, reintentos y diario (N7)."""

import time
from collections import Counter

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import begin_write
from ..deps import get_session, get_settings
from ..errors import ApiError
from ..models import QUEUE_MODES, Course, CourseJournal, GenerationRun, Job
from ..security import require_role
from ..services import jobs as job_service
from ..services.journal import journal_text, pending_entries

router = APIRouter(tags=["queue"])
admin = [Depends(require_role("admin"))]


class GateWrite(BaseModel):
    mode: str
    remaining: int = Field(default=0, ge=0, le=100000)
    window_start: str | None = None
    window_end: str | None = None


def _iso(value):
    return value.isoformat() + "Z" if value else None


def _job_row(job: Job) -> dict:
    return {"id": job.id, "type": job.type, "profile": job.profile, "status": job.status,
            "course_id": job.course_id, "chunk_id": job.chunk_id, "priority": job.priority,
            "attempts": job.attempts, "claimed_by": job.claimed_by, "error": job.error,
            "cancel_requested": bool(job.cancel_requested), "progress": job.progress,
            "lease_expires_at": _iso(job.lease_expires_at), "created_at": _iso(job.created_at)}


@router.get("/admin/queue", dependencies=admin)
def queue_state(request: Request, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    control = job_service.get_control(session, settings)
    session.commit()
    reason = job_service.gate_reason(control, settings)
    counts: dict[str, dict[str, int]] = {}
    for status, type_, n in session.execute(select(Job.status, Job.type, func.count()).group_by(Job.status, Job.type)):
        counts.setdefault(status, {})[type_] = n
    current = [_job_row(j) for j in session.scalars(select(Job).where(Job.status == "claimed"))]
    contacts = request.app.state.worker_contacts
    worker = None
    if contacts:
        worker_id, info = max(contacts.items(), key=lambda kv: kv[1]["at"])
        worker = {"worker_id": worker_id, "last_contact_s": round(time.time() - info["at"], 1),
                  "profiles": info.get("profiles"), "capabilities": info.get("capabilities")}
    return {"control": {"mode": control.mode, "remaining": control.remaining,
                        "window_start": control.window_start, "window_end": control.window_end},
            "gate": {"open": reason is None, "reason": reason},
            "counts": counts, "current": current, "worker": worker}


@router.put("/admin/queue", dependencies=admin)
def set_gate(body: GateWrite, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    if body.mode not in QUEUE_MODES:
        raise ApiError(422, "invalid_mode", f"modo desconocido: {body.mode}", {"modes": list(QUEUE_MODES)})
    begin_write(session)
    try:
        control = job_service.set_control(session, settings, body.mode, body.remaining,
                                          body.window_start, body.window_end)
    except ValueError as exc:
        session.rollback()
        raise ApiError(422, "invalid_gate", str(exc)) from exc
    session.commit()
    return {"mode": control.mode, "remaining": control.remaining,
            "window_start": control.window_start, "window_end": control.window_end}


@router.post("/admin/queue/stop-current", dependencies=admin)
def stop_current(pause: bool = Query(True), session: Session = Depends(get_session),
                 settings: Settings = Depends(get_settings)):
    """Pide cancelar el trabajo en curso (y pausa la compuerta salvo pause=false)."""
    return {"cancel_requested": job_service.stop_current(session, settings, pause), "paused": pause}


@router.get("/admin/jobs", dependencies=admin)
def list_jobs(status: str | None = None, type: str | None = None, limit: int = Query(100, ge=1, le=500),
              session: Session = Depends(get_session)):
    query = select(Job).order_by(Job.id.desc()).limit(limit)
    if status:
        query = query.where(Job.status == status)
    if type:
        query = query.where(Job.type == type)
    return {"jobs": [_job_row(j) for j in session.scalars(query)]}


@router.get("/admin/jobs/{job_id}", dependencies=admin)
def job_detail(job_id: int, session: Session = Depends(get_session)):
    job = session.get(Job, job_id)
    if job is None:
        raise ApiError(404, "job_not_found", "trabajo inexistente")
    runs = session.scalars(select(GenerationRun).where(GenerationRun.job_id == job_id).order_by(GenerationRun.id))
    return {**_job_row(job), "payload_keys": sorted(job.payload),
            "runs": [{"id": r.id, "outcome": r.outcome, "model": r.model, "prompt_id": r.prompt_id,
                      "prompt_version": r.prompt_version, "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
                      "duration_ms": r.duration_ms, "attempt": r.attempt, "error": r.error} for r in runs]}


@router.post("/admin/jobs/{job_id}/retry", dependencies=admin)
def retry_job(job_id: int, session: Session = Depends(get_session)):
    begin_write(session)
    job = session.get(Job, job_id)
    if job is None:
        session.rollback()
        raise ApiError(404, "job_not_found", "trabajo inexistente")
    if job.status != "failed" or job.invalidated_at is not None:
        session.rollback()
        raise ApiError(409, "not_retryable", "solo se reintentan trabajos fallidos con origen vigente")
    job.status, job.attempts, job.error, job.claimed_by, job.lease_expires_at = "pending", 0, None, None, None
    session.commit()
    return _job_row(job)


@router.get("/courses/{slug}/journal", dependencies=[Depends(require_role("review"))])
def course_journal(slug: str, session: Session = Depends(get_session)):
    course = session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise ApiError(404, "course_not_found", f"asignatura desconocida: {slug}")
    journal = session.get(CourseJournal, course.id)
    return {"course": slug, "text": journal_text(session, course.id),
            "compacted_tokens": journal.tokens if journal else 0,
            "pending_entries": len(pending_entries(session, course.id))}
