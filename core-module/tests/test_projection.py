"""Proyección a disco y sync inversa manual (decisión 16)."""

import re

import yaml
from sqlalchemy import select

from app.models import DocumentChunk, Question
from app.services.projection import project_document_questions
from tests.conftest import NOTES_MD, headers, make_course


def _doc_with_question(client, session, settings):
    make_course(client)
    resp = client.post(
        "/courses/grafos/documents",
        files={"file": ("apuntes.md", NOTES_MD.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    doc_id = resp.json()["id"]
    chunk = session.scalars(select(DocumentChunk)).first()
    q = Question(course_id=doc_id, chunk_id=chunk.id, payload={
        "statement": "¿Qué es BFS?", "answer": "Recorrido por niveles",
        "distractors": ["DFS", "Dijkstra", "Kruskal"], "explanation": "Usa cola FIFO.",
    })
    session.add(q)
    session.commit()
    from app.models import Document
    document = session.get(Document, doc_id)
    path = project_document_questions(session, document, settings)
    session.commit()
    return doc_id, q, path


def test_proyeccion_escribe_frontmatter_con_uuid(client, session, settings):
    _, q, path = _doc_with_question(client, session, settings)
    text = path.read_text()
    assert path.name == "apuntes-questions.md"
    fm = yaml.safe_load(text.split("---")[1])
    assert fm["questions"][0]["id"] == q.id
    assert fm["questions"][0]["statement"] == "¿Qué es BFS?"


def test_sync_uuid_conocido_actualiza_solo_payload(client, session, settings):
    _, q, path = _doc_with_question(client, session, settings)
    text = path.read_text()
    text = text.replace("¿Qué es BFS?", "¿Qué es BFS y para qué sirve?")
    path.write_text(text)

    resp = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert resp.json()["updated"] == 1
    session.expire_all()
    q = session.get(Question, q.id)
    assert q.payload["statement"] == "¿Qué es BFS y para qué sirve?"
    assert q.state is None or q.state.reps == 0  # progreso intacto (decisión 15)


def test_sync_uuid_desconocido_importa_manual(client, session, settings):
    _, q, path = _doc_with_question(client, session, settings)
    text = path.read_text()
    fm = yaml.safe_load(text.split("---")[1])
    fm["questions"].append({
        "id": "55555555-5555-5555-5555-555555555555",
        "type": "mcq", "chunk_id": None,
        "statement": "Pregunta manual", "answer": "42",
        "distractors": ["1", "2", "3"], "explanation": "",
    })
    head, _, _ = text.split("---", 2)[0], None, None
    body = text.split("---", 2)[2]
    path.write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True) + "---\n" + body)

    resp = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert resp.json()["imported"] == 1
    manual = session.get(Question, "55555555-5555-5555-5555-555555555555")
    assert manual.chunk_id is None and manual.status == "active"


def test_sync_bloque_ausente_suspende_no_borra(client, session, settings):
    _, q, path = _doc_with_question(client, session, settings)
    text = path.read_text()
    fm = yaml.safe_load(text.split("---")[1])
    fm["questions"] = []  # bloque eliminado a mano
    body = text.split("---", 2)[2]
    path.write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True) + "---\n" + body)

    resp = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert resp.json()["suspended"] == 1
    session.expire_all()
    q = session.get(Question, q.id)
    assert q is not None and q.status == "suspended"  # nunca borrar
