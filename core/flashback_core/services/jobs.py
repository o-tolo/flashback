"""Cola pull con compuerta y leases (D13, D14, N7).

- Claim atómico: una sola sentencia UPDATE ... WHERE id=(SELECT ...) RETURNING.
- La compuerta (QueueControl) decide si `claim` entrega trabajo: pausada,
  ejecutar N, vaciar o ventana horaria. El Core nunca llama al Worker: su único
  canal de control es la respuesta a `claim` y a `heartbeat` (cancel_requested).
- Leases caducados vuelven a `pending` en el siguiente claim; sin intentos, `failed`.
- Un resultado tardío se acepta mientras el trabajo no esté `done`.
- `release` devuelve a `pending` sin consumir intento (respuesta a la cancelación).
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import begin_write
from ..models import QUEUE_MODES, Job, NoteBuild, QueueControl, utcnow


def get_control(session: Session, settings: Settings) -> QueueControl:
    control = session.get(QueueControl, 1)
    if control is None:
        control = QueueControl(id=1, mode=settings.queue_default_mode, remaining=0)
        session.add(control)
        session.flush()
    return control


def set_control(session: Session, settings: Settings, mode: str, remaining: int = 0,
                window_start: str | None = None, window_end: str | None = None) -> QueueControl:
    if mode not in QUEUE_MODES:
        raise ValueError(f"modo de compuerta desconocido: {mode}")
    if mode == "run_n" and remaining < 1:
        raise ValueError("run_n exige remaining >= 1")
    if mode == "window":
        for value in (window_start, window_end):
            _parse_hhmm(value)
    control = get_control(session, settings)
    control.mode, control.remaining = mode, remaining if mode == "run_n" else 0
    control.window_start, control.window_end = (window_start, window_end) if mode == "window" else (None, None)
    return control


def _parse_hhmm(value: str | None) -> time:
    try:
        hour, minute = (value or "").split(":")
        return time(int(hour), int(minute))
    except (ValueError, TypeError) as exc:
        raise ValueError("la ventana usa el formato HH:MM") from exc


def gate_reason(control: QueueControl, settings: Settings, now: datetime | None = None) -> str | None:
    """None si la compuerta está abierta; si no, el motivo que verá el Worker."""
    if control.mode == "paused":
        return "gate_closed"
    if control.mode == "run_n":
        return None if control.remaining > 0 else "quota_done"
    if control.mode == "window":
        local = (now or utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(settings.user_timezone)).time()
        start, end = _parse_hhmm(control.window_start), _parse_hhmm(control.window_end)
        inside = start <= local < end if start <= end else (local >= start or local < end)
        return None if inside else "window_closed"
    return None  # drain


def requeue_expired(session: Session, settings: Settings) -> None:
    now = utcnow()
    expired = list(session.scalars(select(Job).where(Job.status == "claimed", Job.lease_expires_at < now,
                                                    Job.build_id.is_not(None))))
    session.execute(text(
        "UPDATE jobs SET status='failed', error='max intentos agotados', cancel_requested=0, progress=NULL "
        "WHERE status='claimed' AND lease_expires_at < :now AND attempts >= :max"),
        {"now": now, "max": settings.job_max_attempts})
    session.execute(text(
        "UPDATE jobs SET status='pending', claimed_by=NULL, lease_expires_at=NULL, cancel_requested=0, progress=NULL "
        "WHERE status='claimed' AND lease_expires_at < :now AND attempts < :max"),
        {"now": now, "max": settings.job_max_attempts})
    for job in expired:
        session.refresh(job)
        build = session.get(NoteBuild, job.build_id)
        if build is None:
            continue
        if build.status == "cancelled":
            job.status, job.error, job.claimed_by = "failed", "cancelado", None
            job.cancel_requested, job.lease_expires_at = False, None
        elif job.status == "failed" and build.status not in ("ready", "failed"):
            build.status, build.error, build.finished_at = "failed", f"{job.step}: {job.error}", now
    session.flush()


def claim(session: Session, worker_id: str, settings: Settings,
          profiles: list[str] | None = None, job_types: list[str] | None = None
          ) -> tuple[Job | None, str | None]:
    """Devuelve (trabajo, None) o (None, motivo) con motivo en empty|gate_closed|window_closed|quota_done."""
    begin_write(session)
    requeue_expired(session, settings)
    control = get_control(session, settings)
    reason = gate_reason(control, settings)
    if reason is not None:
        session.commit()
        return None, reason
    clauses, params = ["status='pending'"], {"worker": worker_id,
        "expires": utcnow() + timedelta(minutes=settings.lease_minutes)}
    if profiles is not None:
        names = {f"p{i}": value for i, value in enumerate(profiles)}
        clauses.append("profile IN (" + ",".join(f":{k}" for k in names) + ")") if names else clauses.append("0")
        params.update(names)
    if job_types is not None:
        names = {f"t{i}": value for i, value in enumerate(job_types)}
        clauses.append("type IN (" + ",".join(f":{k}" for k in names) + ")") if names else clauses.append("0")
        params.update(names)
    row = session.execute(text(
        "UPDATE jobs SET status='claimed', claimed_by=:worker, lease_expires_at=:expires, "
        "attempts=attempts+1, cancel_requested=0, progress=NULL "
        f"WHERE id = (SELECT id FROM jobs WHERE {' AND '.join(clauses)} "
        "ORDER BY priority DESC, created_at ASC, id ASC LIMIT 1) RETURNING id"), params).fetchone()
    if row is None:
        if control.mode == "drain" and not session.scalar(select(Job.id).where(
                Job.status.in_(["pending", "claimed"])).limit(1)):
            control.mode = "paused"  # «vaciar» termina cuando no queda trabajo
        session.commit()
        return None, "empty"
    if control.mode == "run_n":
        control.remaining -= 1
    job = session.get(Job, row[0])
    session.commit()
    return job, None


def heartbeat(session: Session, job_id: int, worker_id: str, settings: Settings,
              progress: dict | None = None) -> Job | None:
    """Renueva el lease y guarda el progreso; None si el trabajo no es de este worker."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.lease_expires_at = utcnow() + timedelta(minutes=settings.lease_minutes)
    if progress is not None:
        job.progress = {**progress, "at": utcnow().isoformat()}
    session.commit()
    return job


def release(session: Session, job_id: int, worker_id: str, settings: Settings) -> Job | None:
    """Liberación voluntaria: vuelve a pending SIN consumir intento."""
    begin_write(session)
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        session.rollback()
        return None
    build = session.get(NoteBuild, job.build_id) if job.build_id else None
    cancelled = build is not None and build.status == "cancelled"
    job.status, job.claimed_by, job.lease_expires_at = ("failed" if cancelled else "pending"), None, None
    if cancelled:
        job.error = "cancelado"
    job.attempts = max(0, job.attempts - 1)
    job.cancel_requested, job.progress = False, None
    control = get_control(session, settings)
    if control.mode == "run_n":
        control.remaining += 1  # un trabajo liberado no gasta cuota
    session.commit()
    return job


def fail(session: Session, job_id: int, worker_id: str, settings: Settings, *,
         error_kind: str, message: str) -> Job | None:
    """Error del Worker: el intento ya se consumió al reclamar; reencola si quedan intentos."""
    begin_write(session)
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        session.rollback()
        return None
    job.error = f"{error_kind}: {message}"[:2000]
    job.cancel_requested, job.progress, job.lease_expires_at = False, None, None
    if error_kind == "input_too_large" or job.attempts >= settings.job_max_attempts:
        job.status = "failed"
    else:
        job.status, job.claimed_by = "pending", None
    build = session.get(NoteBuild, job.build_id) if job.build_id else None
    if build is not None and build.status == "cancelled":
        job.status, job.error = "failed", "cancelado"
    elif build is not None and job.status == "failed" and build.status != "ready":
        build.status, build.error, build.finished_at = "failed", f"{job.step}: {job.error}", utcnow()
    if job.status == "failed":
        settle_failed_questions(session, job, settings)
    session.commit()
    return job


def settle_failed_questions(session: Session, job: Job, settings: Settings, retire: bool = True) -> None:
    """Un trabajo de preguntas que se rinde no puede dejar a sus hermanas esperando una verificación que ya no llegará.

    Una corrección que agota sus intentos retira su pregunta (como `unfixable`; `retire=False` en un conflicto de resultado,
    donde la pregunta ya cambió por otra vía); después se verifica lo que quedó esperando en el fragmento.
    """
    if job.type not in ("node_question", "fix_question"):
        return
    from .verification import flush_waiting_questions, retire_failed_fix
    session.flush()  # el estado `failed` del trabajo debe ser visible: un trabajo fallido ya no genera nada
    if job.type == "fix_question" and retire:
        retire_failed_fix(session, job)
        session.flush()
    flush_waiting_questions(session, settings)


def accept_result(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Marca done aunque el lease haya caducado; None si ya estaba done (no-op)."""
    job = session.get(Job, job_id)
    if job is None or job.status == "done":
        return None
    job.status, job.error, job.claimed_by = "done", None, worker_id
    job.lease_expires_at, job.cancel_requested, job.progress = None, False, None
    return job


def stop_current(session: Session, settings: Settings, pause: bool = True) -> int:
    """«Detener trabajo actual»: pide cancelar los claimed; el Worker lo sabrá en su próximo heartbeat."""
    begin_write(session)
    count = session.execute(text("UPDATE jobs SET cancel_requested=1 WHERE status='claimed'")).rowcount
    if pause:
        get_control(session, settings).mode = "paused"
    session.commit()
    return count
