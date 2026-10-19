"""Descarga paginada e incremental del protocolo de réplica v1."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..mobile_dto import SyncPage
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.mobile_sync import read_page

router = APIRouter(prefix="/sync", tags=["mobile-sync"], dependencies=[Depends(require_role("review"))])


@router.get("/bootstrap", response_model=SyncPage,
            responses={400: {"description": "Cursor inválido"}, 410: {"description": "Repetir bootstrap"}})
def bootstrap(cursor: str | None = Query(None, max_length=2048), limit: int = Query(100, ge=1, le=500),
              session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
              scheduler: Scheduler = Depends(get_scheduler)):
    return read_page(session, settings, scheduler, "bootstrap", cursor, limit)


@router.get("/changes", response_model=SyncPage,
            responses={400: {"description": "Cursor inválido o ausente"}, 410: {"description": "Repetir bootstrap"}})
def changes(cursor: str = Query(..., max_length=2048), limit: int = Query(100, ge=1, le=500),
            session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
            scheduler: Scheduler = Depends(get_scheduler)):
    return read_page(session, settings, scheduler, "changes", cursor, limit)
