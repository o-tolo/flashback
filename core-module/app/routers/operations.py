"""Operación administrativa y generación exclusivamente manual."""

import hashlib
from uuid import uuid4
from typing import Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_scheduler, get_session, get_settings
from ..models import Document, GeneratedArtifact, Job, Question, QuestionState, ReviewLog, JudgeDecision, Tag, utcnow
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.embeddings import EmbeddingClient
from ..services.generation import generate_more
from ..services.paths import course_path, data_path
from ..services.projection import _atomic_write, project_document_questions
from ..services.mcq import validate_mcq
from ..services.questions import question_document, question_source_is_current, repair_question_states
from ..services.judges import SUSPENDING_VERDICTS
from ..services.stats import coverage
from .courses import CourseCreate, _get_course, _serialize_course

router = APIRouter(tags=["operations"])


class CourseUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    description: str = Field(default="", max_length=10000)
    tags: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        return CourseCreate.valid_tags(values)


class TagWrite(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")


class QuestionStatusWrite(BaseModel):
    status: Literal["active", "suspended"]


def _tag(session, tag_id):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(404, "etiqueta desconocida")
    return tag


def _commit_unique(session):
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre ya existente") from exc


def _document(session, slug, document_id):
    course = _get_course(session, slug)
    document = session.get(Document, document_id)
    if document is None or document.course_id != course.id or document.deleted_at is not None:
        raise HTTPException(404, "documento vigente no encontrado en la asignatura")
    return course, document


@router.put("/courses/{slug}", dependencies=[Depends(require_role("admin"))])
def update_course(slug: str, body: CourseUpdate, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    course.name, course.description = body.name.strip(), body.description
    course.tags = []
    for name in body.tags:
        course.tags.append(session.scalar(select(Tag).where(Tag.name == name)) or Tag(name=name))
    _atomic_write(course_path(settings, slug, "course.yaml"), yaml.safe_dump(
        {"name": course.name, "description": course.description}, allow_unicode=True))
    session.commit()
    return _serialize_course(course)


@router.delete("/courses/{slug}", dependencies=[Depends(require_role("admin"))])
def delete_course(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    for model in (Document, Question, Job, GeneratedArtifact):
        if session.scalar(select(model.id).where(model.course_id == course.id).limit(1)) is not None:
            raise HTTPException(409, "la asignatura contiene datos; no se elimina su historial")
    root = course_path(settings, slug)
    if root.exists() and any(p.is_symlink() or (p.is_file() and p != root / "course.yaml") for p in root.rglob("*")):
        raise HTTPException(409, "la asignatura contiene archivos sin indexar")
    archived = data_path(settings, "archive", "courses", f"{slug}-{uuid4()}")
    if root.exists():
        archived.parent.mkdir(parents=True, exist_ok=True)
        root.rename(archived)
    session.delete(course)
    try:
        session.commit()
    except Exception:
        session.rollback()
        if archived.exists() and not root.exists():
            archived.rename(root)
        raise
    return {"deleted": slug, "archived": str(archived.relative_to(settings.data_dir.resolve())) if archived.exists() else None}


@router.get("/tags", dependencies=[Depends(require_role("review"))])
def list_tags(session: Session = Depends(get_session)):
    return {"tags": [{"id": t.id, "name": t.name} for t in session.scalars(select(Tag).order_by(Tag.name))]}


@router.get("/tags/{tag_id}", dependencies=[Depends(require_role("review"))])
def read_tag(tag_id: int, session: Session = Depends(get_session)):
    tag = _tag(session, tag_id)
    return {"id": tag.id, "name": tag.name}


@router.post("/tags", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_tag(body: TagWrite, session: Session = Depends(get_session)):
    tag = Tag(name=body.name.strip())
    session.add(tag)
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


@router.put("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def update_tag(tag_id: int, body: TagWrite, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    tag.name = body.name.strip()
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


@router.delete("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    session.delete(tag)
    session.commit()
    return {"deleted": tag_id}


@router.get("/courses/{slug}/coverage", dependencies=[Depends(require_role("review"))])
def course_coverage(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN"))
    course = _get_course(session, slug)
    return {"course_slug": slug, **coverage(session, course.id, settings)}


@router.post("/courses/{slug}/documents/{document_id}/generate-more", dependencies=[Depends(require_role("admin"))])
def enqueue_more(slug: str, document_id: int, n: int = Query(1, ge=1, le=100),
                 session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    _, document = _document(session, slug, document_id)
    ids = generate_more(session, document, settings, n)
    session.commit()
    return {"enqueued": len(ids), "job_ids": ids}


@router.post("/courses/{slug}/documents/{document_id}/summarize", dependencies=[Depends(require_role("admin"))])
def summarize(slug: str, document_id: int, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course, document = _document(session, slug, document_id)
    content = course_path(settings, slug, document.relative_path).read_text(encoding="utf-8")
    if hashlib.sha256(content.encode()).hexdigest() != document.content_hash:
        raise HTTPException(409, "el Markdown cambió; ejecuta rescan o súbelo antes de resumir")
    artifact = session.scalar(select(GeneratedArtifact).where(GeneratedArtifact.course_id == course.id,
        GeneratedArtifact.kind == "summary", GeneratedArtifact.document_id == document.id))
    job = Job(type="summarize_document", course_id=course.id, priority=settings.priority_manual,
              payload={"document_id": document.id, "content": content, "content_hash": document.content_hash,
                       "base_revision": artifact.revision if artifact else 0, "language": document.language})
    session.add(job)
    session.commit()
    return {"job_id": job.id}


@router.post("/courses/{slug}/scratchpad", dependencies=[Depends(require_role("admin"))])
def scratchpad(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    from ..services.artifacts import source_versions
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    artifacts = list(session.scalars(select(GeneratedArtifact).where(GeneratedArtifact.course_id == course.id).order_by(GeneratedArtifact.id)))
    previous = next((a.content for a in artifacts if a.kind == "scratchpad"), "")
    revision = next((a.revision for a in artifacts if a.kind == "scratchpad"), 0)
    job = Job(type="update_scratchpad", course_id=course.id, priority=settings.priority_manual,
              payload={"scratchpad": previous, "base_revision": revision,
                       "source_versions": source_versions(session, course.id),
                       "summaries": [{"document_id": a.document_id, "content": a.content} for a in artifacts if a.kind == "summary"]})
    session.add(job)
    session.commit()
    return {"job_id": job.id}


@router.post("/admin/embeddings/retry", dependencies=[Depends(require_role("admin"))])
def retry_embeddings(limit: int = Query(100, ge=1, le=500), session: Session = Depends(get_session),
                     settings: Settings = Depends(get_settings), embedder: EmbeddingClient = Depends(get_embedder)):
    from ..services.pending_embeddings import retry_questions
    session.execute(text("BEGIN IMMEDIATE"))
    outcome = retry_questions(session, settings, embedder, limit)
    session.commit()
    return outcome


@router.put("/admin/questions/{question_id}/status", dependencies=[Depends(require_role("admin"))])
def set_question_status(question_id: str, body: QuestionStatusWrite, session: Session = Depends(get_session),
                        settings: Settings = Depends(get_settings), scheduler: Scheduler = Depends(get_scheduler)):
    session.execute(text("BEGIN IMMEDIATE"))
    question = session.get(Question, question_id)
    if question is None:
        raise HTTPException(404, "pregunta desconocida")
    if body.status == "active":
        if not question_source_is_current(session, question):
            raise HTTPException(409, "origen no vigente; no se reactiva")
        if session.scalar(select(JudgeDecision.id).where(JudgeDecision.question_id == question_id,
            JudgeDecision.verdict.in_(SUSPENDING_VERDICTS), JudgeDecision.reverted.is_(False)).limit(1)):
            raise HTTPException(409, "revierte primero las decisiones negativas del juez")
        try:
            if question.type != "mcq":
                raise ValueError("tipo no repasable")
            validate_mcq(question.payload, settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    changed = question.status != body.status
    question.status, question.source_suspended = body.status, False
    if body.status == "active":
        try:
            repair_question_states(session, scheduler, [question_id])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    document = question_document(session, question)
    if changed and document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"question_id": question_id, "status": question.status}


@router.delete("/admin/questions/{question_id}", dependencies=[Depends(require_role("admin"))])
def delete_question(question_id: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    question = session.get(Question, question_id)
    if question is None:
        raise HTTPException(404, "pregunta desconocida")
    state = session.get(QuestionState, question_id)
    if ((state is not None and state.reps > 0)
        or session.scalar(select(ReviewLog.id).where(ReviewLog.question_id == question_id).limit(1))
        or session.scalar(select(JudgeDecision.id).where((JudgeDecision.question_id == question_id) | (JudgeDecision.related_question_id == question_id)).limit(1))):
        raise HTTPException(409, "pregunta con historial; usa suspensión")
    document = question_document(session, question)
    for job in session.scalars(select(Job).where(Job.status.in_(["pending", "claimed", "failed"]))):
        if question_id in (job.payload.get("question_id"), job.payload.get("related_question_id")):
            job.status, job.invalidated_at, job.error = "failed", utcnow(), "pregunta eliminada"
            job.lease_expires_at = None
    session.delete(question)
    session.flush()
    if document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"deleted": question_id}
