"""Alta, archivo y búsqueda de Fuentes inmutables."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4

from sqlalchemy import select, text
from ..db import begin_write
from ..errors import ApiError
from ..models import Source, SourceUnit
from .chunker import _display_math_ranges, _markdown_blocks, _md, _source_lines
from .dedup import mark_embedded
from .extractors import extractor_for
from .journal import estimate_tokens
from .paths import course_path, data_path
from .projection import _atomic_write


@dataclass
class UnitPart:
    content: str
    heading_path: str
    start: int
    end: int
    parent: str
    level: int


def split_source_units(markdown, max_tokens, min_tokens):
    """Divide por bloques Markdown y conserva exactamente todos los caracteres."""
    lines = _source_lines(markdown)
    parsed = _md.parse(markdown)
    math_ranges = _display_math_ranges(lines, parsed)
    headings = {}
    stack = []
    for i, token in enumerate(parsed):
        if token.type != "heading_open" or token.level != 0 or token.map is None:
            continue
        start = token.map[0]
        if any(a <= start < b for a, b in math_ranges):
            continue
        level = int(token.tag[1])
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = " > ".join(item[1] for item in stack)
        stack.append((level, parsed[i + 1].content.strip()))
        headings[start] = (" > ".join(item[1] for item in stack), parent, level)
    blocks = _markdown_blocks(markdown)
    parts = []
    offset = 0
    line_number = 0
    path, parent, level = "", "", 0
    for block in blocks:
        if line_number in headings:
            path, parent, level = headings[line_number]
        block_tokens = _md.parse(block)
        protected = (any(t.type in ("fence", "code_block", "table_open") for t in block_tokens)
                     or _display_math_ranges(_source_lines(block), block_tokens))
        pieces = []
        remaining = block
        limit = max_tokens * 4
        if not protected:
            while len(remaining) > limit:
                cut = remaining.rfind(" ", 0, limit + 1)
                cut = cut + 1 if cut > 0 else limit
                pieces.append(remaining[:cut])
                remaining = remaining[cut:]
        pieces.append(remaining)
        for piece in pieces:
            if not piece:
                continue
            end = offset + len(piece)
            if (parts and parts[-1].heading_path == path and len(parts[-1].content + piece) <= limit):
                parts[-1].content += piece
                parts[-1].end = end
            else:
                parts.append(UnitPart(piece, path, offset, end, parent, level))
            offset = end
        line_number += block.count("\n")
    merged = []
    for part in parts:
        if (merged and part.level and part.level == merged[-1].level and part.parent == merged[-1].parent
                and part.heading_path != merged[-1].heading_path
                and min(estimate_tokens(part.content), estimate_tokens(merged[-1].content)) < min_tokens
                and len(merged[-1].content + part.content) <= max_tokens * 4):
            merged[-1].content += part.content
            merged[-1].end = part.end
            merged[-1].heading_path = part.parent
        else:
            merged.append(part)
    return merged if markdown.strip() else []


def _write_original(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            name = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def add_source(session, course, filename, stream, role, settings, embedder):
    if role not in ("base", "reference"):
        raise ApiError(422, "invalid_role", "El rol debe ser base o reference.")
    extractor, media_type, suffix = extractor_for(filename, settings)
    data = stream.read(settings.source_max_bytes + 1)
    if len(data) > settings.source_max_bytes:
        raise ApiError(413, "source_too_large", "El archivo supera el tamaño máximo permitido.")
    digest = hashlib.sha256(data).hexdigest()
    begin_write(session)
    existing = session.scalar(select(Source).where(Source.course_id == course.id, Source.content_hash == digest))
    if existing:
        return existing, "duplicate"
    source = Source(course_id=course.id, role=role, original_name=Path(filename.replace("\\", "/")).name,
                    media_type=media_type, relative_dir="pending", content_hash=digest,
                    extractor=f"{extractor.name}@{extractor.version}", extract_status="ok", extract_warnings=[], text_tokens=0)
    session.add(source)
    session.flush()
    source.relative_dir = f"sources/{source.id}"
    directory = course_path(settings, course.slug, source.relative_dir)
    if directory.exists():
        raise ApiError(409, "source_path_exists", "La carpeta de la fuente ya existe; revisa el almacenamiento.")
    try:
        _write_original(directory / f"original{suffix}", data)
        result = extractor.extract(directory / f"original{suffix}")
        source.extract_status = result.status
        source.extract_warnings = result.warnings
        source.text_tokens = estimate_tokens(result.markdown)
        _atomic_write(directory / "extracted.md", result.markdown)
        if result.status == "ok":
            for ordinal, part in enumerate(split_source_units(result.markdown, settings.source_unit_max_tokens, settings.source_unit_min_tokens)):
                pages = [p.page for p in result.pages if p.end > part.start and p.start < part.end]
                session.add(SourceUnit(source_id=source.id, ordinal=ordinal, heading_path=part.heading_path,
                    page_start=min(pages) if pages else None, page_end=max(pages) if pages else None,
                    content=part.content, content_hash=hashlib.sha256(part.content.encode()).hexdigest(),
                    tokens=estimate_tokens(part.content)))
            session.flush()
            if role == "reference":
                for unit in source.units:
                    session.execute(text("INSERT INTO fts_units(rowid,content,heading_path) VALUES (:id,:content,:heading)"),
                        {"id": unit.id, "content": unit.content, "heading": unit.heading_path})
                embed_units(session, list(source.units), embedder)
        session.commit()
    except Exception:
        session.rollback()
        shutil.rmtree(directory, ignore_errors=True)
        raise
    return source, "created"


def embed_units(session, units, embedder):
    if not units:
        return 0
    vectors = embedder.embed([u.content for u in units], kind="document")
    if not vectors:
        return 0
    for unit, vector in zip(units, vectors):
        session.execute(text("INSERT INTO vec_units(rowid,embedding) VALUES (:id,:vector)"), {"id": unit.id, "vector": str(vector)})
        mark_embedded(unit)
    return len(units)


def retry_source_embeddings(session, embedder, limit=100):
    units = list(session.scalars(select(SourceUnit).join(Source).where(Source.role == "reference", SourceUnit.embedded_at.is_(None)).order_by(SourceUnit.id).limit(limit)))
    return embed_units(session, units, embedder)


def source_in_use(session, source):
    """H6 sustituirá esta comprobación cuando existan builds."""
    return False


def delete_source(session, source, settings):
    begin_write(session)
    if source_in_use(session, source):
        raise ApiError(409, "source_in_use", "La fuente está en uso.")
    directory = course_path(settings, source.course.slug, source.relative_dir)
    archived = None
    if directory.exists():
        if any(p.is_symlink() for p in directory.rglob("*")):
            raise ApiError(409, "unsafe_source", "La carpeta de la fuente contiene enlaces simbólicos.")
        archived = data_path(settings, "archive", "sources", source.course.slug, f"{source.id}-{uuid4().hex}")
        archived.parent.mkdir(parents=True, exist_ok=True)
        directory.rename(archived)
    try:
        session.delete(source)
        session.commit()
    except Exception:
        session.rollback()
        if archived:
            archived.rename(directory)
        raise


def search_reference_units(session, course_id, query, k, embedder):
    if k <= 0 or not query.strip():
        return []
    terms = re.findall(r"\w+", query, re.UNICODE)
    ids = []
    if terms:
        match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
        rows = session.execute(text("SELECT u.id FROM fts_units f JOIN source_units u ON u.id=f.rowid JOIN sources s ON s.id=u.source_id WHERE fts_units MATCH :query AND s.course_id=:course AND s.role='reference' ORDER BY bm25(fts_units),u.id LIMIT :k"), {"query": match, "course": course_id, "k": k}).scalars()
        ids.extend(rows)
    vectors = embedder.embed([query], kind="query") if embedder else None
    if vectors:
        rows = session.execute(text("SELECT u.id, vec_distance_cosine(v.embedding,:vector) distance FROM vec_units v JOIN source_units u ON u.id=v.rowid JOIN sources s ON s.id=u.source_id WHERE s.course_id=:course AND s.role='reference' ORDER BY distance,u.id LIMIT :k"), {"vector": str(vectors[0]), "course": course_id, "k": k}).scalars()
        ids.extend(rows)
    return [session.get(SourceUnit, id_) for id_ in list(dict.fromkeys(ids))[:k]]
