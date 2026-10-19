import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    CheckConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ReviewGroup(TimestampMixin, Base):
    __tablename__ = "review_groups"
    __table_args__ = (CheckConstraint("weight > 0", name="positive_group_weight"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Course(TimestampMixin, Base):
    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String, unique=True, index=True)
    name: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(Text, default="")
    review_group_id: Mapped[int] = mapped_column(ForeignKey("review_groups.id"), default=1)

    tags: Mapped[list["Tag"]] = relationship(
        secondary="course_tags", back_populates="courses"
    )


class Tag(TimestampMixin, Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True)

    courses: Mapped[list[Course]] = relationship(
        secondary="course_tags", back_populates="tags"
    )


class CourseTag(Base):
    __tablename__ = "course_tags"

    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


MATERIAL_TYPES = ("note", "exercise", "exam")
MATERIAL_SUBDIRS = {"note": "apuntes", "exercise": "ejercicios", "exam": "pruebas"}
CHUNKER_VERSION = 2


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    relative_path: Mapped[str] = mapped_column(String)
    material_type: Mapped[str] = mapped_column(String, default="note")
    language: Mapped[str] = mapped_column(String(2), default="es")
    content_hash: Mapped[str] = mapped_column(String(64))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    chunker_version: Mapped[int] = mapped_column(Integer, default=CHUNKER_VERSION, server_default="1")

    course: Mapped[Course] = relationship()
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan",
        order_by="DocumentChunk.ordinal",
    )


class DocumentChunk(TimestampMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    heading_path: Mapped[str] = mapped_column(String, default="")
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    document: Mapped[Document] = relationship(back_populates="chunks")


QUESTION_STATUSES = ("active", "suspended", "stale")


class Question(TimestampMixin, Base):
    __tablename__ = "questions"

    # UUID en texto: necesario para la proyección a disco (decisión 16).
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    # Procedencia (decisión 10). Nullable: preguntas manuales y SET NULL si el
    # documento desaparece, para no perder historial de repaso.
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    source_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_suspended: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    type: Mapped[str] = mapped_column(String, default="mcq")
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String, default="active", index=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    state: Mapped["QuestionState"] = relationship(
        back_populates="question", cascade="all, delete-orphan", uselist=False
    )


CARD_STATES = ("new", "learning", "review", "relearning")


class QuestionState(Base):
    __tablename__ = "question_states"

    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    stability: Mapped[float] = mapped_column(Float, default=0.0)
    difficulty: Mapped[float] = mapped_column(Float, default=0.0)
    due: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    state: Mapped[str] = mapped_column(String, default="new")
    reps: Mapped[int] = mapped_column(Integer, default=0)
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    last_review: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    question: Mapped[Question] = relationship(back_populates="state")


RATINGS = ("again", "hard", "good", "easy")
RATING_VALUES = {"again": 1, "hard": 2, "good": 3, "easy": 4}


class ReviewLog(Base):
    __tablename__ = "review_logs"

    # UUID generado por el cliente: idempotencia de reintentos offline (decisión 21).
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    rating: Mapped[str] = mapped_column(String)
    correct: Mapped[bool] = mapped_column(Boolean)
    elapsed_ms: Mapped[int] = mapped_column(Integer)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    scheduler_version: Mapped[str] = mapped_column(String, default="bitacora-fsrs-5-v1",
                                                   server_default="bitacora-fsrs-5-v1")


class ReviewReplayBase(Base):
    __tablename__ = "review_replay_bases"

    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[dict] = mapped_column(JSON)
    through_at: Mapped[datetime] = mapped_column(DateTime)
    reason: Mapped[str] = mapped_column(String)


class SyncMeta(Base):
    __tablename__ = "sync_meta"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    epoch: Mapped[str] = mapped_column(String)
    secret: Mapped[str] = mapped_column(String)


class SyncChange(Base):
    __tablename__ = "sync_changes"
    __table_args__ = {"sqlite_autoincrement": True}
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String)
    entity_id: Mapped[str] = mapped_column(String)
    operation: Mapped[str] = mapped_column(String)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class GeneratedArtifact(TimestampMixin, Base):
    __tablename__ = "generated_artifacts"
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String)
    relative_path: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)


JOB_TYPES = (
    "generate_chunk",
    "judge_qa",
    "judge_dedup",
    "summarize_document",
    "update_scratchpad",
)
JOB_STATUSES = ("pending", "claimed", "done", "failed")


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String)
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=True
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String, default="pending", index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    claimed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class JudgeDecision(TimestampMixin, Base):
    __tablename__ = "judge_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # qa | dedup
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    related_question_id: Mapped[str | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), nullable=True
    )
    verdict: Mapped[str] = mapped_column(String)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    reverted: Mapped[bool] = mapped_column(Boolean, default=False)
    previous_status: Mapped[str | None] = mapped_column(String, nullable=True)
    previous_source_suspended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    question_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    related_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
