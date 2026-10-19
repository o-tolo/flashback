"""Asignaturas, documentos, generación manual, sync inversa, rescan."""

import yaml
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_scheduler, get_session, get_settings
from ..models import (
    MATERIAL_SUBDIRS,
    MATERIAL_TYPES,
    Course,
    Document,
    Question,
    Job,
    Tag,
)
from ..security import require_role
from ..scheduler.base import Scheduler
from ..services.embeddings import EmbeddingClient
from ..services.ingest import enqueue_generation, ingest_document, rescan
from ..services.projection import (
    ProjectionValidationError, read_document_questions, sync_document_questions,
)
from ..services.questions import repair_question_states
from ..services.paths import course_path, validate_relative, validate_slug
from ..services.projection import _atomic_write

router = APIRouter(tags=["courses"])

COURSE_SUBDIRS = [
    *(f"input/{s}" for s in MATERIAL_SUBDIRS.values()),
    "output/questions",
    "output/summaries",
    "output/scratchpad",
]


class CourseCreate(BaseModel):
    slug: str
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    description: str = Field(default="", max_length=10000)
    tags: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value):
        return validate_slug(value)

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        if any(not name.strip() or len(name) > 120 for name in values):
            raise ValueError("etiqueta vacía o demasiado larga")
        return list(dict.fromkeys(name.strip() for name in values))


class GenerateRequest(BaseModel):
    document_ids: list[int] = Field(min_length=1, max_length=500)

    @field_validator("document_ids", mode="before")
    @classmethod
    def valid_ids(cls, value):
        if not isinstance(value, list) or any(type(i) is not int or i < 1 for i in value):
            raise ValueError("document_ids debe contener enteros positivos")
        return value


def _get_course(session: Session, slug: str) -> Course:
    validate_slug(slug)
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
        "review_group_id": course.review_group_id,
        "tags": [t.name for t in course.tags],
    }


def _serialize_document(doc: Document) -> dict:
    return {
        "id": doc.id,
        "relative_path": doc.relative_path,
        "material_type": doc.material_type,
        "language": doc.language,
        "content_hash": doc.content_hash,
        "chunks": sum(chunk.retired_at is None for chunk in doc.chunks),
        "deleted_at": doc.deleted_at.isoformat() if doc.deleted_at else None,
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
    session.execute(text("BEGIN IMMEDIATE"))
    course_dir = course_path(settings, body.slug)
    for subdir in COURSE_SUBDIRS:
        course_path(settings, body.slug, subdir)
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
    for subdir in COURSE_SUBDIRS:
        course_path(settings, body.slug, subdir).mkdir(parents=True, exist_ok=True)
    _atomic_write(course_path(settings, body.slug, "course.yaml"),
        yaml.safe_dump({"name": body.name, "description": body.description},
                       allow_unicode=True)
    )
    session.commit()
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
    dependencies=[Depends(require_role("sync"))],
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
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    filename = validate_relative(file.filename or "")
    if not filename.endswith(".md"):
        raise HTTPException(422, "solo se admiten archivos .md")
    raw = file.file.read(settings.max_upload_bytes + 1)
    if len(raw) > settings.max_upload_bytes:
        raise HTTPException(413, "Markdown demasiado grande")
    try:
        markdown = raw.decode("utf-8")
    except UnicodeError as exc:
        raise HTTPException(422, "Markdown debe ser UTF-8") from exc
    relative_path = f"input/{MATERIAL_SUBDIRS[material_type]}/{filename}"
    target = course_path(settings, slug, relative_path)
    _atomic_write(target, markdown)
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
    scheduler: Scheduler = Depends(get_scheduler),
):
    """Sync inversa manual de la proyección a disco (decisión 16)."""
    course = _get_course(session, slug)
    totals = {"updated": 0, "imported": 0, "suspended": 0}
    try:
        session.execute(text("BEGIN IMMEDIATE"))
        plans, seen = [], set()
        for document in session.scalars(select(Document).where(
            Document.course_id == course.id, Document.deleted_at.is_(None),
        ).order_by(Document.id)):
            blocks = read_document_questions(document, settings)
            if blocks is None:
                continue
            for block in blocks:
                if block["id"] in seen:
                    raise ProjectionValidationError(f"UUID duplicado entre documentos: {block['id']}")
                seen.add(block["id"])
            plans.append((document, blocks))
        for document, blocks in plans:
            stats = sync_document_questions(session, document, settings, blocks)
            for key in totals:
                totals[key] += stats[key]
        repair_question_states(session, scheduler, list(seen))
        session.commit()
    except ProjectionValidationError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from exc
    return totals


@router.post("/admin/rescan", dependencies=[Depends(require_role("admin"))])
def admin_rescan(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    """Única vía de detectar archivos copiados por el explorador (decisión 8)."""
    try:
        return rescan(session, settings, embedder)
    except (ValueError, yaml.YAMLError) as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from exc
