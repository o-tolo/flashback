"""Consultas administrativas de calidad y repaso."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..deps import get_session, get_settings
from ..security import require_role
from ..services.graph_health import graph_stats
from ..services.quality import coverage_overview, flag_overview, quality_metrics, review_stats, reviewer_backend

router = APIRouter(prefix="/admin", tags=["quality"], dependencies=[Depends(require_role("admin"))])


@router.get("/quality")
def quality(session: Session = Depends(get_session)):
    return {"metrics": quality_metrics(session), "reviewer": reviewer_backend(session)}


@router.get("/flags")
def flags(session: Session = Depends(get_session), settings=Depends(get_settings)):
    return flag_overview(session, settings)


@router.get("/graph")
def graph(session: Session = Depends(get_session)):
    return graph_stats(session)


@router.get("/stats/coverage")
def coverage(session: Session = Depends(get_session), settings=Depends(get_settings)):
    return {"courses": coverage_overview(session, settings)}


@router.get("/stats/reviews")
def reviews(days: int = Query(default=30, ge=1, le=3650), session: Session = Depends(get_session),
            settings=Depends(get_settings)):
    return review_stats(session, settings, days)
