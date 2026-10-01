"""Asignaturas, documentos, generación manual, sync inversa, rescan."""

import yaml
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_session, get_settings
from ..models import (
    MATERIAL_SUBDIRS,
    MATERIAL_TYPES,
    Course,
    Document,
    Tag,
)
from ..security import require_role
from ..services.embeddings import EmbeddingClient
from ..services.ingest import enqueue_generation, ingest_document, rescan
from ..services.projection import sync_document_questions

router = APIRouter(tags=["courses"])

COURSE_SUBDIRS = [
    *(f"input/{s}" for s in MATERIAL_SUBDIRS.values()),
    "output/questions",
    "output/summaries",
    "output/scratchpad",
]


class CourseCreate(BaseModel):
    slug: str
    name: str
    description: str = ""
    tags: list[str] = []


class GenerateRequest(BaseModel):
    document_ids: list[int]


def _get_course(session: Session, slug: str) -> Course:
    course = session.execute(
        select(Course).where(Course.slug == slug)
    ).scalar_one_or_none()
    if course is None:
        raise HTTPException(404, f"asignatura desconocida: {slug}")
    return course


def _serialize_course(course: Course) -> dict:
    return {
        "id": course.id,
        "slug": course.slug,
        "name": course.name,
        "description": course.description,
        "tags": [t.name for t in course.tags],
    }


def _serialize_document(doc: Document) -> dict:
    return {
        "id": doc.id,
        "relative_path": doc.relative_path,
        "material_type": doc.material_type,
        "language": doc.language,
        "content_hash": doc.content_hash,
        "chunks": len(doc.chunks),
    }


@router.get("/courses", dependencies=[Depends(require_role("review"))])
def list_courses(session: Session = Depends(get_session)):
    courses = session.scalars(select(Course).order_by(Course.slug)).all()
    return {"courses": [_serialize_course(c) for c in courses]}


@router.post("/courses", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_course(
    body: CourseCreate,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    if session.execute(
        select(Course).where(Course.slug == body.slug)
    ).scalar_one_or_none():
        raise HTTPException(409, f"slug ya existe: {body.slug}")
    course = Course(slug=body.slug, name=body.name, description=body.description)
    for tag_name in body.tags:
        tag = session.execute(
            select(Tag).where(Tag.name == tag_name)
        ).scalar_one_or_none() or Tag(name=tag_name)
        course.tags.append(tag)
    session.add(course)
    session.commit()

    course_dir = settings.courses_dir / body.slug
    for subdir in COURSE_SUBDIRS:
        (course_dir / subdir).mkdir(parents=True, exist_ok=True)
    (course_dir / "course.yaml").write_text(
        yaml.safe_dump({"name": body.name, "description": body.description},
                       allow_unicode=True)
    )
    return _serialize_course(course)


@router.get("/courses/{slug}", dependencies=[Depends(require_role("review"))])
def get_course(slug: str, session: Session = Depends(get_session)):
    course = _get_course(session, slug)
    documents = session.scalars(
        select(Document).where(Document.course_id == course.id)
    ).all()
    return {
        **_serialize_course(course),
        "documents": [_serialize_document(d) for d in documents],
    }


@router.post(
    "/courses/{slug}/documents",
    status_code=201,
    dependencies=[Depends(require_role("admin"))],
)
def upload_document(
    slug: str,
    file: UploadFile,
    material_type: str = "note",
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    """Subida por API: ingiere inmediatamente (decisión 8)."""
    if material_type not in MATERIAL_TYPES:
        raise HTTPException(422, f"material_type inválido: {material_type}")
    course = _get_course(session, slug)
    markdown = file.file.read().decode("utf-8")
    relative_path = f"input/{MATERIAL_SUBDIRS[material_type]}/{file.filename}"
    target = settings.courses_dir / slug / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown)
    document, outcome = ingest_document(
        session, course, relative_path, markdown, material_type, settings, embedder
    )
    return {**_serialize_document(document), "outcome": outcome}


@router.post("/generation", dependencies=[Depends(require_role("admin"))])
def generate(
    body: GenerateRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Confirmación manual por lote (decisión 9)."""
    enqueued = enqueue_generation(session, body.document_ids, settings)
    return {"enqueued": enqueued}


@router.post(
    "/courses/{slug}/sync", dependencies=[Depends(require_role("admin"))]
)
def sync_questions(
    slug: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Sync inversa manual de la proyección a disco (decisión 16)."""
    course = _get_course(session, slug)
    totals = {"updated": 0, "imported": 0, "suspended": 0}
    for document in session.scalars(
        select(Document).where(Document.course_id == course.id)
    ):
        stats = sync_document_questions(session, document, settings)
        for key in totals:
            totals[key] += stats[key]
    return totals


@router.post("/admin/rescan", dependencies=[Depends(require_role("admin"))])
def admin_rescan(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    """Única vía de detectar archivos copiados por el explorador (decisión 8)."""
    return rescan(session, settings, embedder)
