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
from dataclasses import dataclass

from markdown_it import MarkdownIt
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import (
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
    current_lines: list[str] = []
    lines = markdown.splitlines()

    def flush() -> None:
        body = "\n".join(current_lines).strip()
        current_lines.clear()
        if body:
            path = " > ".join(h for _, h in heading_stack)
            sections.append(Section(path, body))

    cursor = 0
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            flush()
            level = int(token.tag[1])
            inline = tokens[i + 1]
            title = inline.content.strip()
            heading_stack = [(l, t) for l, t in heading_stack if l < level]
            heading_stack.append((level, title))
            cursor = token.map[1] if token.map else cursor
        elif token.map:
            start = token.map[0]
            if start >= cursor:
                current_lines.extend(lines[token.map[0] : token.map[1]])
                cursor = token.map[1]
    flush()
    if not sections and markdown.strip():
        sections.append(Section("", markdown.strip()))
    return sections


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
        if same_parent and estimate_tokens(buffer.content) < settings.chunk_min_tokens:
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
        paragraphs = re.split(r"\n\s*\n", section.content)
        current: list[str] = []
        for paragraph in paragraphs:
            candidate = "\n\n".join(current + [paragraph])
            if current and estimate_tokens(candidate) > settings.chunk_max_tokens:
                packed.append(Section(section.heading_path, "\n\n".join(current)))
                current = [paragraph]
            else:
                current.append(paragraph)
        if current:
            packed.append(Section(section.heading_path, "\n\n".join(current)))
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
) -> tuple[Document, bool]:
    """Idempotente. Devuelve (documento, outcome) con outcome en
    "unchanged" | "new" | "changed". Al re-trocear un documento editado
    suspende las preguntas de los fragmentos desaparecidos."""
    doc_hash = content_hash(markdown, settings)
    document = session.execute(
        select(Document).where(
            Document.course_id == course.id, Document.relative_path == relative_path
        )
    ).scalar_one_or_none()

    if document is not None and document.content_hash == doc_hash:
        _embed_chunks_lazy(session, list(document.chunks), settings, embedder)
        session.commit()
        return document, "unchanged"

    new_sections = chunk_markdown(markdown, settings)
    new_hashes = {content_hash(s.content, settings) for s in new_sections}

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
    else:
        vanished = [c for c in document.chunks if c.content_hash not in new_hashes]
        for chunk in vanished:
            # Suspensión selectiva por procedencia (decisión 10), reversible.
            for question in session.scalars(
                select(Question).where(
                    Question.chunk_id == chunk.id, Question.status == "active"
                )
            ):
                question.status = "suspended"
        document.content_hash = doc_hash
        document.material_type = material_type
        for chunk in list(document.chunks):
            session.delete(chunk)
        session.flush()

    chunks = [
        DocumentChunk(
            document_id=document.id,
            ordinal=i,
            heading_path=section.heading_path,
            content=section.content,
            content_hash=content_hash(section.content, settings),
        )
        for i, section in enumerate(new_sections)
    ]
    session.add_all(chunks)
    session.flush()
    _embed_chunks_lazy(session, chunks, settings, embedder)
    session.commit()
    return document, outcome


def enqueue_generation(
    session: Session, document_ids: list[int], settings: Settings
) -> int:
    """Confirmación manual por lote (decisión 9): encola un generate_chunk por
    fragmento sin trabajo pendiente/idéntico ya encolado."""
    enqueued = 0
    for document_id in document_ids:
        document = session.get(Document, document_id)
        if document is None:
            continue
        for chunk in document.chunks:
            already = session.execute(
                select(Job).where(
                    Job.type == "generate_chunk",
                    Job.chunk_id == chunk.id,
                    Job.status.in_(["pending", "claimed"]),
                )
            ).scalar_one_or_none()
            if already is not None:
                continue
            session.add(Job(
                type="generate_chunk",
                course_id=document.course_id,
                chunk_id=chunk.id,
                payload={
                    "heading_path": chunk.heading_path,
                    "content": chunk.content,
                    "language": document.language,
                },
                priority=settings.priority_manual,
            ))
            enqueued += 1
    session.commit()
    return enqueued


def rescan(
    session: Session, settings: Settings, embedder: EmbeddingClient
) -> dict:
    """Detección manual de archivos copiados por el explorador (decisión 8)."""
    import yaml

    stats = {"courses": 0, "documents_new": 0, "documents_changed": 0, "documents_gone": 0}
    courses_dir = settings.courses_dir
    courses_dir.mkdir(parents=True, exist_ok=True)

    seen_paths: set[tuple[int, str]] = set()
    for course_dir in sorted(p for p in courses_dir.iterdir() if p.is_dir()):
        slug = course_dir.name
        course = session.execute(
            select(Course).where(Course.slug == slug)
        ).scalar_one_or_none()
        meta_path = course_dir / "course.yaml"
        name, description = slug, ""
        if meta_path.exists():
            meta = yaml.safe_load(meta_path.read_text()) or {}
            name = meta.get("name", slug)
            description = meta.get("description", "")
        if course is None:
            course = Course(slug=slug, name=name, description=description)
            session.add(course)
            session.flush()
            stats["courses"] += 1

        for material_type, subdir in MATERIAL_SUBDIRS.items():
            input_dir = course_dir / "input" / subdir
            if not input_dir.is_dir():
                continue
            for md_file in sorted(input_dir.rglob("*.md")):
                relative_path = str(md_file.relative_to(course_dir))
                seen_paths.add((course.id, relative_path))
                _, outcome = ingest_document(
                    session, course, relative_path, md_file.read_text(),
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
        file_path = settings.courses_dir / document.course.slug / document.relative_path
        if file_path.exists():
            continue
        # Archivo eliminado: suspender preguntas (reversible), nunca borrarlas.
        for question in session.scalars(
            select(Question)
            .join(DocumentChunk, Question.chunk_id == DocumentChunk.id)
            .where(DocumentChunk.document_id == document.id, Question.status == "active")
        ):
            question.status = "suspended"
        session.delete(document)  # chunks en cascada; questions.chunk_id → NULL
        stats["documents_gone"] += 1
    session.commit()
    return stats
