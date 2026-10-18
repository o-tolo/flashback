"""Cola pull con contratos temporales (decisiones 13 y 14).

- Claim atómico: una sola sentencia UPDATE...WHERE id=(SELECT...)RETURNING.
- Leases caducados vuelven a `pending` al procesarse el siguiente claim;
  si agotaron intentos pasan a `failed`.
- Resultado tardío se acepta si el trabajo no está ya `done`.
- `release` devuelve a `pending` sin consumir intento.
"""

from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Job, utcnow


def requeue_expired(session: Session, settings: Settings) -> None:
    now = utcnow()
    session.execute(
        text(
            "UPDATE jobs SET status='failed', error='max intentos agotados' "
            "WHERE status='claimed' AND lease_expires_at < :now "
            "AND attempts >= :max_attempts"
        ),
        {"now": now, "max_attempts": settings.job_max_attempts},
    )
    session.execute(
        text(
            "UPDATE jobs SET status='pending', claimed_by=NULL, lease_expires_at=NULL "
            "WHERE status='claimed' AND lease_expires_at < :now "
            "AND attempts < :max_attempts"
        ),
        {"now": now, "max_attempts": settings.job_max_attempts},
    )


def claim(session: Session, worker_id: str, settings: Settings) -> Job | None:
    requeue_expired(session, settings)
    now = utcnow()
    row = session.execute(
        text(
            "UPDATE jobs SET status='claimed', claimed_by=:worker, "
            "lease_expires_at=:expires, attempts=attempts+1 "
            "WHERE id = ("
            "  SELECT id FROM jobs WHERE status='pending' "
            "  ORDER BY priority DESC, created_at ASC LIMIT 1"
            ") RETURNING id"
        ),
        {
            "worker": worker_id,
            "expires": now + timedelta(minutes=settings.lease_minutes),
        },
    ).fetchone()
    if row is None:
        session.commit()
        return None
    job = session.get(Job, row[0])
    session.commit()
    return job


def heartbeat(session: Session, job_id: int, worker_id: str, settings: Settings) -> Job | None:
    """Renueva lease solo si claimed_by coincide. None si no procede."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.lease_expires_at = utcnow() + timedelta(minutes=settings.lease_minutes)
    session.commit()
    return job


def release(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Liberación voluntaria: vuelve a pending SIN consumir intento."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.status = "pending"
    job.claimed_by = None
    job.lease_expires_at = None
    job.attempts = max(0, job.attempts - 1)
    session.commit()
    return job


def accept_result(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Marca done aunque el lease haya caducado; None si ya estaba done (no-op)."""
    job = session.get(Job, job_id)
    if job is None or job.status == "done":
        return None
    job.status = "done"
    job.error = None
    job.claimed_by = worker_id
    job.lease_expires_at = None
    return job
