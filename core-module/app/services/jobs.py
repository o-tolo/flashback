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
# @details Compara lease_expires_at con UTC actual. Los claims que agotaron job_max_attempts pasan a failed;
# los demás vuelven a pending y pierden dueño/lease.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return None; deja cambios pendientes en la sesión.
# @note No crea temporizadores ni procesos de fondo; claim invoca esta recuperación.
def requeue_expired(session: Session, settings: Settings) -> None:
    # now es UTC sin offset como el almacenamiento histórico; attempts cuenta claims, no heartbeats.
    # El siguiente claim recupera leases caducados y deja failed los que ya agotaron el máximo configurado.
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
# @details Tras recuperar leases, ejecuta UPDATE con subconsulta y RETURNING: prioridad descendente y
# antigüedad FIFO. Incrementa attempts y fija claimed_by y lease_expires_at, confirmando incluso cuando la
# cola está vacía.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Job reservado o None si no hay pendientes.
def claim(session: Session, worker_id: str, settings: Settings) -> Job | None:
    # UPDATE con subconsulta y RETURNING elige/reserva una sola fila atómicamente entre workers concurrentes.
    # priority mayor gana; created_at mantiene FIFO, y expires fija la nueva ventana de posesión temporal.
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
# @details Comprueba existencia, status=claimed y coincidencia de worker_id. No exige que el lease anterior
# siga vigente mientras nadie haya cambiado la reserva.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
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
# @details Solo actúa sobre un claim del mismo worker; pone pending, borra dueño/lease y resta uno a attempts
# sin bajar de cero, confirmando el cambio.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @return Job liberado o None si la reserva no pertenece al worker.
def release(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Liberación voluntaria: vuelve a pending SIN consumir intento."""
    job = session.get(Job, job_id)
    if job is None or job.status != "claimed" or job.claimed_by != worker_id:
        return None
    job.status = "pending"
    # La devolución voluntaria borra dueño/lease y compensa el intento consumido al reclamar el trabajo.
    job.claimed_by = None
    job.lease_expires_at = None
    job.attempts = max(0, job.attempts - 1)
    session.commit()
    return job


## @brief Marca un trabajo como completado después de aplicar un resultado válido.
# @details No rechaza leases caducados ni compara el dueño anterior. Registra el worker que entregó el
# resultado, borra error/lease y deja la confirmación al receptor que aplica sus efectos.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param job_id Identificador entero del trabajo almacenado en la cola.
# @param worker_id Identidad textual del worker que reclama, renueva, libera o entrega el trabajo.
# @return Job actualizado, o None si no existe o ya está done.
# @note La validación del origen y contenido pertenece a process_result y a la ruta HTTP.
def accept_result(session: Session, job_id: int, worker_id: str) -> Job | None:
    """Marca done aunque el lease haya caducado; None si ya estaba done (no-op)."""
    job = session.get(Job, job_id)
    # La validación del contenido/origen corresponde al pipeline; aquí el lease vencido no invalida el resultado.
    # worker_id registra quién lo entregó y el commit queda a cargo de la transacción que aplicó ese resultado.
    if job is None or job.status == "done":
        return None
    job.status = "done"
    job.error = None
    job.claimed_by = worker_id
    job.lease_expires_at = None
    return job
