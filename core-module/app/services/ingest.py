"""Ingestión de Markdown (decisiones 2, 8, 9, 10).

- Markdown = fuente de verdad; la BD es índice derivado.
- Subida por API ingiere de inmediato; archivos copiados a mano solo se
  detectan con POST /admin/rescan (sin watcher ni escaneo al arrancar).
- Detección de cambios por hash de fragmento (SHA-256; opción normalizada):
  hashes desaparecidos → sus preguntas se suspenden (reversible);
  hashes nuevos → fragmentos listos para (re)generar, solo tras confirmación
  manual (endpoint de generación por lote).
- Indexación (trocear/vectorizar) automática e idempotente; generación manual.
"""

import hashlib
import re
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass

from markdown_it import MarkdownIt
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import begin_write
from ..models import (
    CHUNKER_VERSION,
    MATERIAL_SUBDIRS,
    Course,
    Document,
    DocumentChunk,
    Job,
    Question,
    utcnow,
)
from .dedup import insert_chunk_vector, mark_embedded
from .embeddings import EmbeddingClient
from .projection import document_questions, project_document_questions
from .paths import course_path, data_path, validate_relative, validate_slug

_md = MarkdownIt()


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).lower()
    text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def content_hash(text: str, settings: Settings) -> str:
    if settings.hash_normalized:
        text = normalize_text(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    # Aproximación sin tokenizador: ~4 caracteres por token.
    return max(1, len(text) // 4)


@dataclass
class Section:
    heading_path: str
    content: str


def split_sections(markdown: str) -> list[Section]:
    """Trocea por encabezados manteniendo la ruta (ej. 'Grafos > Recorridos > BFS')."""
    tokens = _md.parse(markdown)
    sections: list[Section] = []
    heading_stack: list[tuple[int, str]] = []
    lines = _source_lines(markdown)
    math_ranges = _display_math_ranges(lines, tokens)
    cursor = 0
    pending_heading = ""
    for i, token in enumerate(tokens):
        if token.type != "heading_open" or token.level != 0 or token.map is None:
            continue
        start, end = token.map
        if any(begin <= start < finish for begin, finish in math_ranges):
            continue
        level = int(token.tag[1])
        body = "".join(lines[cursor:start]).strip("\n")
        path = " > ".join(title for _, title in heading_stack)
        if body.strip():
            sections.append(Section(path, body))
        elif heading_stack and level <= heading_stack[-1][0]:
            # Un encabezado sin cuerpo no puede desaparecer al abrir un hermano.
            sections.append(Section(path, pending_heading))
        title = tokens[i + 1].content.strip()
        heading_stack = [(depth, value) for depth, value in heading_stack if depth < level]
        heading_stack.append((level, title))
        pending_heading = "".join(lines[start:end]).strip("\n")
        cursor = end
    body = "".join(lines[cursor:]).strip("\n")
    path = " > ".join(title for _, title in heading_stack)
    if body.strip():
        sections.append(Section(path, body))
    elif heading_stack:
        sections.append(Section(path, pending_heading))
    return sections


def _source_lines(value: str) -> list[str]:
    # Markdown usa líneas físicas LF. No dividir separadores Unicode del texto.
    parts = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [line + "\n" for line in parts[:-1]] + [parts[-1]]


def _display_math_ranges(lines: list[str], tokens) -> list[tuple[int, int]]:
    code = [token.map for token in tokens if token.type in ("fence", "code_block") and token.map]
    ranges = []
    opening = None
    closing = ""
    for index, line in enumerate(lines):
        if any(start <= index < end for start, end in code):
            continue
        stripped = line.strip()
        if opening is not None:
            if stripped.endswith(closing):
                ranges.append((opening, index + 1))
                opening = None
        elif stripped.startswith("$$") and stripped.count("$$") == 1:
            opening, closing = index, "$$"
        elif stripped.startswith("\\[") and not stripped.endswith("\\]"):
            opening, closing = index, "\\]"
    if opening is not None:
        ranges.append((opening, len(lines)))
    return ranges


def _markdown_blocks(content: str) -> list[str]:
    lines = _source_lines(content)
    tokens = _md.parse(content)
    math_ranges = _display_math_ranges(lines, tokens)
    boundaries = {0, len(lines)}
    for token in tokens:
        if token.level == 0 and token.map is not None:
            start = token.map[0]
            if not any(begin < start < end for begin, end in math_ranges):
                boundaries.add(start)
    ordered = sorted(boundaries)
    return ["".join(lines[start:end]) for start, end in zip(ordered, ordered[1:])]


def pack_sections(sections: list[Section], settings: Settings) -> list[Section]:
    """Fusiona secciones pequeñas con la siguiente del mismo padre; subdivide
    las grandes por párrafos. Cotas: CHUNK_MIN_TOKENS / CHUNK_MAX_TOKENS."""
    merged: list[Section] = []
    buffer: Section | None = None
    for section in sections:
        if buffer is None:
            buffer = section
            continue
        same_parent = buffer.heading_path.rsplit(" > ", 1)[0] == section.heading_path.rsplit(" > ", 1)[0]
        # No fusionar rutas distintas: se perdería el encabezado del buffer.
        if same_parent and buffer.heading_path == section.heading_path and estimate_tokens(buffer.content) < settings.chunk_min_tokens:
            buffer = Section(
                section.heading_path,
                f"{buffer.content}\n\n{section.content}",
            )
        else:
            merged.append(buffer)
            buffer = section
    if buffer is not None:
        merged.append(buffer)

    packed: list[Section] = []
    for section in merged:
        if estimate_tokens(section.content) <= settings.chunk_max_tokens:
            packed.append(section)
            continue
        paragraphs = _markdown_blocks(section.content)
        current = ""
        for paragraph in paragraphs:
            candidate = current + paragraph
            if current and estimate_tokens(candidate) > settings.chunk_max_tokens:
                if current.strip():
                    packed.append(Section(section.heading_path, current.strip("\n")))
                current = paragraph
            else:
                current = candidate
        if current.strip():
            packed.append(Section(section.heading_path, current.strip("\n")))
    return packed


def chunk_markdown(markdown: str, settings: Settings) -> list[Section]:
    return pack_sections(split_sections(markdown), settings)


def _embed_chunks_lazy(
    session: Session, chunks: list[DocumentChunk], settings: Settings, embedder: EmbeddingClient
) -> None:
    """Vectoriza fragmentos pendientes si el servicio responde; si no, quedan
    con embedded_at NULL para el reintento perezoso (decisión 20)."""
    pending = [c for c in chunks if c.embedded_at is None]
    if not pending:
        return
    vectors = embedder.embed([c.content for c in pending])
    if vectors is None:
        return
    for chunk, vector in zip(pending, vectors):
        insert_chunk_vector(session, chunk.id, vector)
        mark_embedded(chunk)


def ingest_document(
    session: Session,
    course: Course,
    relative_path: str,
    markdown: str,
    material_type: str,
    settings: Settings,
    embedder: EmbeddingClient,
) -> tuple[Document, str]:
    """Idempotente. Devuelve (documento, outcome) con outcome en
    "unchanged" | "new" | "changed". Al re-trocear un documento editado
    suspende las preguntas de los fragmentos desaparecidos."""
    validate_relative(relative_path)
    course_path(settings, course.slug, relative_path)
    begin_write(session)
    doc_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    document = session.execute(
        select(Document).where(
            Document.course_id == course.id, Document.relative_path == relative_path
        )
    ).scalar_one_or_none()

    if document is not None and document.content_hash == doc_hash and document.chunker_version == CHUNKER_VERSION:
        was_deleted = document.deleted_at is not None
        document.deleted_at = None
        current = [chunk for chunk in document.chunks if chunk.retired_at is None]
        _embed_chunks_lazy(session, current, settings, embedder)
        if was_deleted:
            _restore_source_questions(session, document)
            project_document_questions(session, document, settings)
        session.commit()
        return document, "unchanged"

    new_sections = chunk_markdown(markdown, settings)

    outcome = "changed"
    if document is None:
        document = Document(
            course_id=course.id,
            relative_path=relative_path,
            material_type=material_type,
            content_hash=doc_hash,
        )
        session.add(document)
        session.flush()
        outcome = "new"
    document.content_hash = doc_hash
    document.chunker_version = CHUNKER_VERSION
    document.material_type = material_type
    document.deleted_at = None
    old_chunks = list(document.chunks)
    # Cada hash tiene una cola de ocurrencias. Primero las vigentes, luego las
    # históricas; nunca convertir un conjunto en correspondencia uno-a-uno.
    available = defaultdict(deque)
    for chunk in sorted(old_chunks, key=lambda c: (
        c.retired_at is not None, c.ordinal if c.retired_at is None else c.id, c.id,
    )):
        available[chunk.content_hash].append(chunk)
    temporary_floor = min([0] + [min(c.ordinal, -c.id) for c in old_chunks]) - len(old_chunks) - 1
    for i, chunk in enumerate(old_chunks):
        chunk.ordinal = temporary_floor - i
    session.flush()

    chunks = []
    for ordinal, section in enumerate(new_sections):
        section_hash = content_hash(section.content, settings)
        chunk = available[section_hash].popleft() if available[section_hash] else None
        if chunk is None:
            chunk = DocumentChunk(document_id=document.id, content_hash=section_hash)
            session.add(chunk)
        elif chunk.content != section.content:
            _remove_chunk_vector(session, chunk)
        if chunk.id is not None and (chunk.content != section.content or chunk.heading_path != section.heading_path):
            _invalidate_chunk_jobs(session, chunk)
        chunk.ordinal = ordinal
        chunk.content = section.content
        chunk.heading_path = section.heading_path
        chunk.retired_at = None
        chunks.append(chunk)

    retained = {chunk.id for chunk in chunks if chunk.id is not None}
    for chunk in old_chunks:
        if chunk.id in retained:
            continue
        # Conserva contenido e ID para la procedencia histórica de preguntas/jobs.
        chunk.ordinal = -chunk.id
        if chunk.retired_at is None:
            chunk.retired_at = utcnow()
            _remove_chunk_vector(session, chunk)
            _invalidate_chunk_jobs(session, chunk)
            for question in session.scalars(select(Question).where(
                Question.chunk_id == chunk.id, Question.status == "active",
            )):
                question.status = "suspended"
                question.source_suspended = True
    session.flush()
    _restore_source_questions(session, document)
    _embed_chunks_lazy(session, chunks, settings, embedder)
    if old_chunks:
        project_document_questions(session, document, settings)
    session.commit()
    session.expire(document, ["chunks"])
    return document, outcome


def _remove_chunk_vector(session: Session, chunk: DocumentChunk) -> None:
    session.execute(text("DELETE FROM vec_chunks WHERE rowid=:id"), {"id": chunk.id})
    chunk.embedded_at = None


def _invalidate_chunk_jobs(session: Session, chunk: DocumentChunk) -> None:
    for job in session.scalars(select(Job).where(
        Job.chunk_id == chunk.id, Job.status.in_(["pending", "claimed", "failed"]),
        Job.invalidated_at.is_(None),
    )):
        job.status = "failed"
        job.invalidated_at = utcnow()
        job.error = "origen del trabajo retirado o modificado"
        job.lease_expires_at = None


def _restore_source_questions(session: Session, document: Document) -> None:
    for question in document_questions(session, document):
        if not question.source_suspended or question.status != "suspended":
            continue
        chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
        if document.deleted_at is None and (question.chunk_id is None or (chunk and chunk.retired_at is None)):
            question.status = "active"
            question.source_suspended = False


def enqueue_generation(
    session: Session, document_ids: list[int], settings: Settings
) -> int:
    """Confirmación manual por lote (decisión 9): encola un generate_chunk por
    fragmento sin trabajo pendiente/idéntico ya encolado."""
    from .generation import generation_payload
    begin_write(session)
    enqueued = 0
    for document_id in dict.fromkeys(document_ids):
        document = session.get(Document, document_id)
        if document is None or document.deleted_at is not None:
            continue
        for chunk in document.chunks:
            if chunk.retired_at is not None:
                continue
            already = session.execute(
                select(Job).where(
                    Job.type == "generate_chunk",
                    Job.chunk_id == chunk.id,
                    Job.status.in_(["pending", "claimed"]),
                ).limit(1)
            ).scalar_one_or_none()
            if already is not None:
                continue
            session.add(Job(
                type="generate_chunk",
                course_id=document.course_id,
                chunk_id=chunk.id,
                payload=generation_payload(session, document, chunk, settings),
                priority=settings.priority_manual,
            ))
            session.flush()
            enqueued += 1
    session.commit()
    return enqueued


def rescan(
    session: Session, settings: Settings, embedder: EmbeddingClient
) -> dict:
    """Detección manual de archivos copiados por el explorador (decisión 8)."""
    import yaml

    stats = {"courses": 0, "documents_new": 0, "documents_changed": 0, "documents_gone": 0}
    courses_dir = data_path(settings, "courses")
    courses_dir.mkdir(parents=True, exist_ok=True)

    seen_paths: set[tuple[int, str]] = set()
    for course_dir in sorted(p for p in courses_dir.iterdir() if p.is_dir()):
        slug = course_dir.name
        validate_slug(slug)
        course_path(settings, slug)
        begin_write(session)
        course = session.execute(
            select(Course).where(Course.slug == slug)
        ).scalar_one_or_none()
        meta_path = course_path(settings, slug, "course.yaml")
        name, description = slug, ""
        if meta_path.exists():
            meta = yaml.safe_load(meta_path.read_text()) or {}
            if not isinstance(meta, dict) or not isinstance(meta.get("name", slug), str) or not meta.get("name", slug).strip() or not isinstance(meta.get("description", ""), str):
                raise ValueError("course.yaml inválido")
            name = meta.get("name", slug)
            description = meta.get("description", "")
        if course is None:
            course = Course(slug=slug, name=name, description=description)
            session.add(course)
            session.flush()
            stats["courses"] += 1
        elif meta_path.exists():
            course.name, course.description = name, description

        for material_type, subdir in MATERIAL_SUBDIRS.items():
            input_dir = course_path(settings, slug, f"input/{subdir}")
            if not input_dir.is_dir():
                continue
            for md_file in sorted(input_dir.rglob("*.md")):
                relative_path = str(md_file.relative_to(course_dir))
                source = course_path(settings, slug, relative_path)
                begin_write(session)
                seen_paths.add((course.id, relative_path))
                _, outcome = ingest_document(
                    session, course, relative_path, source.read_text(encoding="utf-8"),
                    material_type, settings, embedder,
                )
                if outcome == "new":
                    stats["documents_new"] += 1
                elif outcome == "changed":
                    stats["documents_changed"] += 1

    documents = session.execute(select(Document)).scalars().all()
    for document in documents:
        if (document.course_id, document.relative_path) in seen_paths:
            continue
        file_path = course_path(settings, document.course.slug, document.relative_path)
        if file_path.exists():
            continue
        if document.deleted_at is not None:
            continue
        # Archivo eliminado: suspender preguntas (reversible), nunca borrarlas.
        document.deleted_at = utcnow()
        for question in document_questions(session, document):
            if question.status == "active":
                question.status = "suspended"
                question.source_suspended = True
        for chunk in document.chunks:
            _remove_chunk_vector(session, chunk)
            _invalidate_chunk_jobs(session, chunk)
        project_document_questions(session, document, settings)
        stats["documents_gone"] += 1
    session.commit()
    return stats
