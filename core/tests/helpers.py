"""Ayudantes compartidos por las pruebas del Core."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from flashback_core.models import Document, Question, QuestionState
from tests.conftest import headers, make_course


PAYLOAD = {
    "statement": "¿Qué estructura usa BFS?", "answer": "Cola",
    "distractors": ["Pila", "Montículo", "Árbol"], "explanation": "FIFO.",
}
MARKDOWN = "# A\n\nAlpha.\n\n# B\n\nBeta.\n\n# C\n\nGamma.\n"


def upload(client, content=MARKDOWN, filename="apuntes.md"):
    response = client.post(
        "/courses/grafos/documents",
        files={"file": (filename, content.encode(), "text/markdown")},
        headers=headers("admin"),
    )
    assert response.status_code == 201, response.text
    return response.json()


def setup_document(client, session, settings, content=MARKDOWN, filename="apuntes.md"):
    settings.chunk_min_tokens = 0
    if not session.scalars(select(Document)).first():
        make_course(client)
    data = upload(client, content, filename)
    return session.get(Document, data["id"])


def question_for(session, document, chunk=None):
    question = Question(
        course_id=document.course_id, chunk_id=(chunk or document.chunks[0]).id,
        payload=dict(PAYLOAD),
    )
    session.add(question)
    session.flush()
    session.add(QuestionState(question_id=question.id))
    session.commit()
    return question


def review(client, question_id):
    response = client.post("/reviews", headers=headers("review"), json={"reviews": [{
        "id": str(uuid4()), "question_id": question_id, "correct": True,
        "elapsed_ms": 6000, "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }]})
    assert response.status_code == 200, response.text
    assert response.json()["outcomes"][0]["status"] == "applied"


def fix_output(question_id, question=None, journal="Corregida."):
    """Salida de fix_question: un item por pregunta; sin `question` es `unfixable`."""
    return {"items": [{"id": question_id, "result": "fixed" if question else "unfixable", "question": question}],
            "journal_entry": journal}
