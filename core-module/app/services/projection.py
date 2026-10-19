"""Proyección a disco editable (decisión 16).

Cada documento con preguntas activas se proyecta a
`output/questions/<id>/<documento>-questions.md`: frontmatter YAML con la lista
completa de preguntas (UUID + payload + fragmento de origen) y un cuerpo
legible. La sync inversa es SOLO manual (endpoint), nunca watcher:
- UUID conocido con texto distinto → actualizar solo el payload.
- UUID desconocido → importar como pregunta manual (chunk_id NULL).
- Pregunta en BD sin bloque en el archivo → suspender, nunca borrar.

SQLite y filesystem no comparten transacción. La marca persistente dirty se
confirma antes de publicar y solo se limpia después de un rename atómico.
"""

import logging
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy import event, or_, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import Settings
from ..models import Document, DocumentChunk, Question
from .mcq import MCQValidationError, validate_mcq
from .questions import create_reviewable_question
from .paths import course_path

QUESTIONS_SUBDIR = Path("output") / "questions"
logger = logging.getLogger(__name__)


class ProjectionValidationError(ValueError):
    pass


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in seen:
                    raise ProjectionValidationError(f"clave YAML duplicada: {key}")
                seen.add(key)
            except TypeError as exc:
                raise ProjectionValidationError("clave YAML inválida") from exc
        return super().construct_mapping(node, deep=deep)


def projection_path(document: Document, settings: Settings) -> Path:
    stem = Path(document.relative_path).stem
    return course_path(settings, document.course.slug,
                       f"output/questions/{document.id}/{stem}-questions.md")


def _legacy_path(document: Document, settings: Settings) -> Path:
    return course_path(settings, document.course.slug, f"output/questions/{Path(document.relative_path).stem}-questions.md")


def document_questions(session: Session, document: Document) -> list[Question]:
    return list(session.scalars(select(Question).where(or_(
        Question.source_document_id == document.id,
        Question.chunk_id.in_(select(DocumentChunk.id).where(DocumentChunk.document_id == document.id)),
    )).order_by(Question.created_at, Question.id)))


def _question_block(question: Question) -> dict:
    return {
        "id": question.id,
        "type": question.type,
        "chunk_id": question.chunk_id,
        "statement": question.payload.get("statement", ""),
        "answer": question.payload.get("answer", ""),
        "distractors": question.payload.get("distractors", []),
        "explanation": question.payload.get("explanation", ""),
    }


def _render(session: Session, document: Document) -> str:
    questions = [q for q in document_questions(session, document) if q.status == "active"]
    frontmatter = {"document": document.relative_path, "questions": [_question_block(q) for q in questions]}
    body_lines = [f"# Preguntas de {document.relative_path}", ""]
    for q in questions:
        body_lines.append(f"## {q.payload.get('statement', '')}")
        body_lines.append(f"- **Respuesta**: {q.payload.get('answer', '')}")
        for d in q.payload.get("distractors", []):
            body_lines.append(f"- {d}")
        if q.payload.get("explanation"):
            body_lines.append(f"- _{q.payload['explanation']}_")
        body_lines.append("")
    return "---\n" + yaml.safe_dump(frontmatter, allow_unicode=True) + "---\n\n" + "\n".join(body_lines)


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def repair_projections(bind, settings: Settings, document_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    with Session(bind=bind) as session:
        ids = list(session.scalars(select(Document.id).where(Document.projection_dirty.is_(True))))
    for document_id in ids:
        if document_ids is not None and document_id not in document_ids:
            continue
        with Session(bind=bind) as session:
            # Serializa el snapshot/export con las escrituras SQLite concurrentes.
            session.execute(text("BEGIN IMMEDIATE"))
            document = session.get(Document, document_id)
            if document is None or not document.projection_dirty:
                continue
            try:
                _atomic_write(projection_path(document, settings), _render(session, document))
            except (OSError, ValueError) as exc:
                document.projection_error = str(exc)
                stats["failed"] += 1
                logger.warning("Proyección pendiente para documento %s: %s", document_id, exc)
            else:
                document.projection_dirty = False
                document.projection_error = None
                stats["projected"] += 1
            session.commit()
    return stats


def _after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return
    pending = session.info.pop("question_projections", {})
    for document_id, settings in pending.items():
        try:
            repair_projections(session.get_bind(), settings, [document_id])
        except Exception:
            # El commit ya ocurrió. La marca dirty permite reparar tras reiniciar.
            logger.exception("No se pudo publicar la proyección del documento %s", document_id)


def _after_rollback(session: Session) -> None:
    session.info.pop("question_projections", None)


def project_document_questions(session: Session, document: Document, settings: Settings) -> Path:
    """Programa una proyección reparable; solo publica después del commit."""
    document.projection_dirty = True
    # La publicación usa otra sesión; la instancia original puede seguir en True.
    flag_modified(document, "projection_dirty")
    session.info.setdefault("question_projections", {})[document.id] = settings
    if not session.info.get("question_projection_events"):
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_rollback", _after_rollback)
        session.info["question_projection_events"] = True
    return projection_path(document, settings)


def read_document_questions(document: Document, settings: Settings) -> list[dict] | None:
    try:
        path = projection_path(document, settings)
    except ValueError as exc:
        raise ProjectionValidationError(str(exc)) from exc
    if not path.exists():
        path = _legacy_path(document, settings)
    if not path.exists():
        return None
    if document.projection_dirty:
        raise ProjectionValidationError("proyección pendiente: repárala antes de sincronizar")
    try:
        content = path.read_text(encoding="utf-8")
        match = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", content, re.S | re.M)
        if match is None:
            raise ProjectionValidationError("frontmatter YAML ausente o sin cierre")
        data = yaml.load(match.group(1), Loader=_UniqueKeyLoader)
    except (yaml.YAMLError, UnicodeError, OSError) as exc:
        raise ProjectionValidationError(f"frontmatter ilegible: {path.name}") from exc
    if not isinstance(data, dict) or data.get("document") != document.relative_path:
        raise ProjectionValidationError("frontmatter no corresponde al documento; revisa archivos antiguos homónimos")
    if not isinstance(data.get("questions"), list):
        raise ProjectionValidationError("questions debe ser una lista")
    blocks, seen = [], set()
    for block in data["questions"]:
        if not isinstance(block, dict):
            raise ProjectionValidationError("bloque de pregunta inválido")
        try:
            question_id = str(UUID(block["id"]))
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise ProjectionValidationError("UUID de pregunta inválido") from exc
        if question_id in seen:
            raise ProjectionValidationError(f"UUID duplicado: {question_id}")
        seen.add(question_id)
        blocks.append({**block, **_validated_payload(block, settings), "id": question_id})
    return blocks


def sync_document_questions(session: Session, document: Document, settings: Settings,
                            blocks: list[dict] | None = None) -> dict:
    """Aplica una sync ya validada sin commit: el llamador confirma el lote completo."""
    if blocks is None:
        blocks = read_document_questions(document, settings)
    stats = {"updated": 0, "imported": 0, "suspended": 0}
    if blocks is None:
        return stats
    blocks = [{**block, **_validated_payload(block, settings)} for block in blocks]
    by_id = {block["id"]: block for block in blocks}
    db_questions = document_questions(session, document)
    for question in db_questions:
        block = by_id.pop(question.id, None)
        if block is None:
            if question.status == "active":
                question.status = "suspended"  # nunca borrar
                question.source_suspended = False
                stats["suspended"] += 1
            continue
        _update_payload(session, question, block, stats)
        question.source_document_id = document.id
    for block in by_id.values():
        existing = session.get(Question, block["id"])
        if existing is not None:
            # Compatibilidad con preguntas manuales antiguas sin asociación.
            if (existing.course_id != document.course_id or existing.source_document_id is not None
                    or existing.chunk_id is not None):
                raise ProjectionValidationError(f"UUID ya pertenece a otro documento: {existing.id}")
            existing.source_document_id = document.id
            _update_payload(session, existing, block, stats)
            continue
        create_reviewable_question(
            session, id=block["id"],  # conserva el UUID del archivo
            course_id=document.course_id, source_document_id=document.id,
            chunk_id=None,  # pregunta creada manualmente
            type=block.get("type", "mcq"), payload=_payload(block), status="active",
        )
        stats["imported"] += 1
    session.flush()
    return stats


def _payload(block: dict) -> dict:
    return {"statement": block["statement"].strip(), "answer": block["answer"].strip(),
            "distractors": list(block["distractors"]), "explanation": block.get("explanation", "").strip()}


def _validated_payload(block: dict, settings: Settings) -> dict:
    if block.get("type", "mcq") != "mcq":
        raise ProjectionValidationError("solo se admite el tipo mcq en la sincronización actual")
    try:
        return validate_mcq(block, settings)
    except MCQValidationError as exc:
        raise ProjectionValidationError(str(exc)) from exc


def _update_payload(session: Session, question: Question, block: dict, stats: dict) -> None:
    new_payload = _payload(block)
    # Editar texto jamás toca question_states (decisión 15).
    if new_payload != question.payload:
        question.payload = new_payload
        session.execute(text("DELETE FROM vec_questions WHERE question_id=:id"), {"id": question.id})
        question.embedded_at = None
        stats["updated"] += 1
