## @file jobs.py
# @brief Cola pull atómica con leases renovables y aceptación idempotente de resultados tardíos.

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


## @brief Recupera reservas caducadas cuando se intenta obtener trabajo nuevo.
# @details Marca failed las reservas caducadas que agotaron job_max_attempts y devuelve las demás a pending.
# @param session Sesión donde se actualizan los trabajos caducados.
# @param settings Máximo de intentos permitidos al recuperar una reserva.
# @note No crea temporizadores ni procesos de fondo; claim invoca esta recuperación.
def requeue_expired(session: Session, settings: Settings) -> None:
    # Comprobamos qué reservas han vencido y marcamos failed las que agotaron sus intentos.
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


## @brief Reserva un trabajo pendiente de forma atómica para un worker.
# @details Recupera leases vencidos, reserva el primer pending por prioridad y antigüedad e incrementa
# attempts. Confirma la reserva antes de devolver el trabajo.
# @param session Sesión que reserva y confirma el trabajo.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @param settings Duración del lease y máximo de intentos.
# @return Job reservado o None si no hay pendientes.
def claim(session: Session, worker_id: str, settings: Settings) -> Job | None:
    # Reservamos una fila con UPDATE RETURNING, por prioridad y antigüedad.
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


## @brief Renueva el lease de un trabajo que sigue reservado por su dueño.
# @details Comprueba status=claimed y coincidencia de worker_id; después confirma el nuevo vencimiento.
# @param session Sesión para comprobar el dueño y confirmar el nuevo lease.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @param settings Duración en minutos que se añade al lease.
# @return Job con nuevo vencimiento confirmado, o None si no procede.
def heartbeat(session: Session, job_id: int, worker_id: str, settings: Settings) -> Job | None:
    """Renueva lease solo si claimed_by coincide. None si no procede."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.lease_expires_at = utcnow() + timedelta(minutes=settings.lease_minutes)
    session.commit()
    return job


## @brief Devuelve voluntariamente un trabajo a la cola sin consumir un intento.
# @details Comprueba el dueño, vuelve a pending y resta un intento sin bajar de cero.
# @param session Sesión donde se devuelve el trabajo a pending.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @return Job liberado o None si la reserva no pertenece al worker.
def release(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Liberación voluntaria: vuelve a pending SIN consumir intento."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.status = "pending"
    # Borramos la reserva y devolvemos el intento consumido al reclamar.
    job.claimed_by = None
    job.lease_expires_at = None
    job.attempts = max(0, job.attempts - 1)
    session.commit()
    return job


## @brief Marca un trabajo como completado después de aplicar un resultado válido.
# @details Marca done, guarda worker_id y borra error y lease. El llamador valida el resultado y confirma sus
# efectos.
# @param session Sesión donde se marca el trabajo como done junto con sus resultados.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @return Job actualizado, o None si no existe o ya está done.
# @note La validación del origen y contenido pertenece a process_result y a la ruta HTTP.
def accept_result(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Marca done aunque el lease haya caducado; None si ya estaba done (no-op)."""
    job = session.get(Job, job_id)
    # Registramos el worker que entregó el resultado y dejamos el commit al pipeline.
    if job is None or job.status == "done":
        return None
    job.status = "done"
    job.error = None
    job.claimed_by = worker_id
    job.lease_expires_at = None
    return job
