## @file mobile_sync.py
# @brief Rutas de bootstrap y deltas paginados para la réplica móvil parcial v1.

"""Descarga paginada e incremental del protocolo de réplica v1."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..mobile_dto import SyncPage
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.mobile_sync import read_page

## @brief Router /sync permitido a review y admin; solo publica la proyección parcial del catálogo y sus
# parámetros.
router = APIRouter(prefix="/sync", tags=["mobile-sync"], dependencies=[Depends(require_role("review"))])


## @brief Descarga el catálogo inicial desde un watermark histórico estable.
# @details La primera página sin cursor fija un corte; las posteriores conservan ese mismo watermark aun con
# escrituras concurrentes. Se omiten bajas y material no repasable, pero sus secuencias avanzan el cursor.
# @param cursor Cursor opaco firmado de la última posición recorrida; None solo inicia bootstrap.
# @param limit Máximo de registros o elementos a procesar en esta llamada, sin consumir cupo por descargar.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return SyncPage con catálogo parcial, parámetros y cursor para continuar o pasar a cambios.
# @exception HTTPException 400 si el cursor es inválido o de otro tipo.
# @exception HTTPException 410 si época, protocolo o parámetros requieren otro bootstrap.
@router.get("/bootstrap", response_model=SyncPage,
            responses={400: {"description": "Cursor inválido"}, 410: {"description": "Repetir bootstrap"}})
def bootstrap(cursor: str | None = Query(None, max_length=2048), limit: int = Query(100, ge=1, le=500),
              session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
              scheduler: Scheduler = Depends(get_scheduler)):
    # Sin cursor se fija watermark; las páginas posteriores reconstruyen el catálogo de ese mismo corte histórico.
    return read_page(session, settings, scheduler, "bootstrap", cursor, limit)


## @brief Descarga modificaciones posteriores al cursor aplicado por el cliente.
# @details Entrega snapshots y tombstones por secuencia global confirmada. Cada petición fija su propio máximo
# visible; el cliente guarda la página y su cursor juntos para poder repetir descargas idempotentemente.
# @param cursor Cursor opaco firmado de la última posición recorrida; None solo inicia bootstrap.
# @param limit Máximo de registros o elementos a procesar en esta llamada, sin consumir cupo por descargar.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return SyncPage con deltas completos y cursores opacos para continuar.
# @exception HTTPException 400 ante cursor inválido.
# @exception HTTPException 410 ante cursor incompatible con la historia o configuración del almacén.
# @note Los límites y la presencia obligatoria del cursor se validan antes del handler mediante Query.
@router.get("/changes", response_model=SyncPage,
            responses={400: {"description": "Cursor inválido o ausente"}, 410: {"description": "Repetir bootstrap"}})
def changes(cursor: str = Query(..., max_length=2048), limit: int = Query(100, ge=1, le=500),
            session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
            scheduler: Scheduler = Depends(get_scheduler)):
    # El cursor obligatorio marca el último cambio aplicado; limit acota la página sin alterar su orden total.
    # La firma/configuración se comprueba en read_page antes de consultar snapshots o indicar reinicio de réplica.
    return read_page(session, settings, scheduler, "changes", cursor, limit)
