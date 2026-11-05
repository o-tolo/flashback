"""API de Fuentes y sus unidades."""
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_session, get_settings
from ..errors import ApiError
from ..models import Course, Source, SourceUnit
from ..security import require_role
from ..services.paths import course_path
from ..services.sources import add_source, delete_source

router = APIRouter(tags=["sources"])


def find_course(session, slug):
    course = session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise ApiError(404, "course_not_found", "Asignatura desconocida.")
    return course


def find_source(session, source_id):
    source = session.get(Source, source_id)
    if source is None:
        raise ApiError(404, "source_not_found", "Fuente desconocida.")
    return source


def serialize_source(source, settings):
    directory = course_path(settings, source.course.slug, source.relative_dir)
    suffix = "." + source.original_name.rsplit(".", 1)[-1].lower()
    original = directory / ("original" + suffix)
    return {"id": source.id, "course_id": source.course_id, "kind": source.kind, "role": source.role,
            "original_name": source.original_name, "media_type": source.media_type, "relative_dir": source.relative_dir,
            "content_hash": source.content_hash, "size": original.stat().st_size if original.exists() else None,
            "extractor": source.extractor, "extract_status": source.extract_status, "extract_warnings": source.extract_warnings,
            "text_tokens": source.text_tokens, "unit_count": len(source.units), "created_at": source.created_at.isoformat()}


@router.post("/courses/{slug}/sources", status_code=201, dependencies=[Depends(require_role("sync"))])
def upload_source(slug: str, file: UploadFile = File(...), role: str = Form(...),
                  session: Session = Depends(get_session), settings: Settings = Depends(get_settings), embedder=Depends(get_embedder)):
    course = find_course(session, slug)
    source, outcome = add_source(session, course, file.filename or "", file.file, role, settings, embedder)
    result = serialize_source(source, settings)
    result["outcome"] = outcome
    if source.extract_status == "rejected":
        result["error"] = {"code": "no_text_layer", "message": source.extract_warnings[0], "details": {}}
    return result


@router.get("/courses/{slug}/sources", dependencies=[Depends(require_role("review"))])
def list_sources(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    course = find_course(session, slug)
    sources = session.scalars(select(Source).where(Source.course_id == course.id).order_by(Source.id)).all()
    return {"sources": [serialize_source(source, settings) for source in sources]}


@router.get("/sources/{source_id}", dependencies=[Depends(require_role("review"))])
def source_detail(source_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                  session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    source = find_source(session, source_id)
    result = serialize_source(source, settings)
    units = session.scalars(select(SourceUnit).where(SourceUnit.source_id == source.id).order_by(SourceUnit.ordinal).offset(offset).limit(limit)).all()
    result["units"] = [{"id": u.id, "ordinal": u.ordinal, "heading_path": u.heading_path,
                        "page_start": u.page_start, "page_end": u.page_end, "content": u.content,
                        "content_hash": u.content_hash, "tokens": u.tokens, "inventory": u.inventory,
                        "integrated_build_id": u.integrated_build_id, "embedded_at": u.embedded_at} for u in units]
    result.update(offset=offset, limit=limit)
    return result


@router.delete("/sources/{source_id}", dependencies=[Depends(require_role("sync"))])
def remove_source(source_id: int, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    source = find_source(session, source_id)
    delete_source(session, source, settings)
    return {"deleted": True}
