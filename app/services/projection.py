"""Proyección a disco editable (decisión 16).

Cada documento con preguntas activas se proyecta a
`output/questions/<documento>-questions.md`: frontmatter YAML con la lista
completa de preguntas (UUID + payload + fragmento de origen) y un cuerpo
legible. La sync inversa es SOLO manual (endpoint), nunca watcher:
- UUID conocido con texto distinto → actualizar solo el payload.
- UUID desconocido → importar como pregunta manual (chunk_id NULL).
- Pregunta en BD sin bloque en el archivo → suspender, nunca borrar.
"""

from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Document, DocumentChunk, Question

QUESTIONS_SUBDIR = Path("output") / "questions"


def projection_path(document: Document, settings: Settings) -> Path:
    stem = Path(document.relative_path).stem
    return (
        settings.courses_dir
        / document.course.slug
        / QUESTIONS_SUBDIR
        / f"{stem}-questions.md"
    )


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


def project_document_questions(
    session: Session, document: Document, settings: Settings
) -> Path:
    """Reescribe el archivo de proyección del documento (idempotente)."""
    questions = session.scalars(
        select(Question)
        .join(DocumentChunk, Question.chunk_id == DocumentChunk.id)
        .where(DocumentChunk.document_id == document.id, Question.status == "active")
        .order_by(Question.created_at)
    ).all()

    path = projection_path(document, settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    frontmatter = {
        "document": document.relative_path,
        "questions": [_question_block(q) for q in questions],
    }
    body_lines = [f"# Preguntas de {document.relative_path}", ""]
    for q in questions:
        body_lines.append(f"## {q.payload.get('statement', '')}")
        body_lines.append(f"- **Respuesta**: {q.payload.get('answer', '')}")
        for d in q.payload.get("distractors", []):
            body_lines.append(f"- {d}")
        if q.payload.get("explanation"):
            body_lines.append(f"- _{q.payload['explanation']}_")
        body_lines.append("")
    content = "---\n" + yaml.safe_dump(frontmatter, allow_unicode=True) + "---\n\n" + "\n".join(body_lines)
    path.write_text(content)
    return path


def sync_document_questions(
    session: Session, document: Document, settings: Settings
) -> dict:
    """Sync inversa manual: archivo → BD. Reglas de la decisión 16."""
    path = projection_path(document, settings)
    stats = {"updated": 0, "imported": 0, "suspended": 0}
    if not path.exists():
        return stats

    text = path.read_text()
    if not text.startswith("---"):
        return stats
    _, fm, _ = text.split("---", 2)
    data = yaml.safe_load(fm) or {}
    blocks = {b["id"]: b for b in data.get("questions", []) if isinstance(b, dict) and b.get("id")}

    db_questions = session.scalars(
        select(Question)
        .join(DocumentChunk, Question.chunk_id == DocumentChunk.id)
        .where(DocumentChunk.document_id == document.id)
    ).all()

    for question in db_questions:
        block = blocks.pop(question.id, None)
        if block is None:
            if question.status == "active":
                question.status = "suspended"  # nunca borrar
                stats["suspended"] += 1
            continue
        new_payload = {
            "statement": str(block.get("statement", "")).strip(),
            "answer": str(block.get("answer", "")).strip(),
            "distractors": [str(d) for d in block.get("distractors", [])],
            "explanation": str(block.get("explanation", "")).strip(),
        }
        # Editar texto jamás toca question_states (decisión 15).
        if new_payload != question.payload:
            question.payload = new_payload
            stats["updated"] += 1

    for block in blocks.values():
        session.add(Question(
            id=str(block["id"]),  # conserva el UUID del archivo
            course_id=document.course_id,
            chunk_id=None,  # pregunta creada manualmente
            type=str(block.get("type", "mcq")),
            payload={
                "statement": str(block.get("statement", "")).strip(),
                "answer": str(block.get("answer", "")).strip(),
                "distractors": [str(d) for d in block.get("distractors", [])],
                "explanation": str(block.get("explanation", "")).strip(),
            },
            status="active",
        ))
        stats["imported"] += 1
    session.commit()
    return stats
