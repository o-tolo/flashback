"""Cobertura de Markdown C2, con casos generados y bloques indivisibles."""

from collections import Counter
import random

import pytest

from flashback_core.services.ingest import chunk_markdown


def nonempty_lines(value):
    return [line for line in value.splitlines() if line.strip()]


@pytest.mark.parametrize("minimum, maximum", [(0, 15), (150, 700), (20, 35)])
def test_generated_markdown_preserves_body_and_every_heading(settings, minimum, maximum):
    settings.chunk_min_tokens = minimum
    settings.chunk_max_tokens = maximum
    rng = random.Random(20261017)
    blocks = [
        "Texto inicial con **énfasis** y acentos.  \nSegunda línea.",
        "    código indentado\n    print('literal')",
        "```python\n# título dentro del código\n\nx = 1\n```",
        "- uno\n  - anidado\n\n- dos",
        "| Columna | Valor |\n| --- | --- |\n| fila | 42 |",
        "$$\nx^2 + y^2\n\n= z^2\n$$",
        "> # Encabezado citado\n>\n> contenido de la cita",
        "Referencia [libro][ref].\n\n[ref]: https://example.invalid/libro \"Título\"",
        "Texto final: $a_b$, <em>HTML</em> y \\[x\\].",
    ]
    for case in range(30):
        selected = rng.sample(blocks, len(blocks))
        titles = [f"Apartado {case}-{index}" for index in range(len(selected))]
        markdown = "# Raíz\n\n" + "\n\n".join(
            f"## {title}\n\n{body}" for title, body in zip(titles, selected)
        ) + "\n"
        chunks = chunk_markdown(markdown, settings)
        actual = Counter(line for chunk in chunks for line in nonempty_lines(chunk.content))
        expected = Counter(line for block in selected for line in nonempty_lines(block))
        assert actual == expected, f"Contenido perdido o duplicado, caso {case}"
        paths = [chunk.heading_path for chunk in chunks]
        assert all(any(title in path for path in paths) for title in ["Raíz", *titles])


@pytest.mark.parametrize("body", [
    "```markdown\n# código\n\nlínea intermedia\n\nlínea final\n```",
    "    línea de código\n\n    otra línea indentada",
    "- primer elemento\n\n  continuación\n\n- segundo elemento",
    "| Columna | Valor |\n| --- | --- |\n| uno | dos |",
    "$$\na + b\n\n+ c\n$$",
    "\\[\nx + y\n\n+ z\n\\]",
])
def test_large_markdown_blocks_remain_intact(settings, body):
    settings.chunk_min_tokens = 0
    settings.chunk_max_tokens = 5
    chunks = chunk_markdown(f"# Fuente\n\nAntes.\n\n{body}\n\nDespués.\n", settings)
    assert any(body in chunk.content for chunk in chunks)
    assert "Antes." in "\n".join(chunk.content for chunk in chunks)
    assert "Después." in "\n".join(chunk.content for chunk in chunks)


@pytest.mark.parametrize("markdown, titles", [
    ("# Raíz\n\n## Vacío\n\n## Con texto\n\nCuerpo.\n\n## Final\n", ["Raíz", "Vacío", "Con texto", "Final"]),
    ("Inicial.\n\nTítulo setext\n=============\n\nFinal.\n", ["Título setext"]),
    ("# Solo encabezado\n", ["Solo encabezado"]),
    ("# Padre\n\n## Hijo\n", ["Padre", "Hijo"]),
])
def test_heading_only_sections_are_not_lost(settings, markdown, titles):
    chunks = chunk_markdown(markdown, settings)
    representation = "\n".join(chunk.heading_path + "\n" + chunk.content for chunk in chunks)
    assert all(title in representation for title in titles)


def test_reference_definitions_and_source_indentation_are_literal(settings):
    settings.chunk_min_tokens = 0
    source = "# Referencias\n\n    código\n\n[ref]: /ruta \"Nombre\"\n\nTexto [enlace][ref].\n"
    chunks = chunk_markdown(source, settings)
    body = "\n".join(chunk.content for chunk in chunks)
    assert '    código' in body
    assert '[ref]: /ruta "Nombre"' in body


def test_unchanged_legacy_body_keeps_chunk_id_and_pending_job(client, session, settings):
    from flashback_core.models import Document, DocumentChunk, Job, Question
    from flashback_core.services.ingest import content_hash
    from tests.conftest import headers, make_course
    from tests.helpers import PAYLOAD, upload

    settings.chunk_min_tokens = 0
    course = make_course(client)
    source = "# Uno\n\nContenido estable.\n\n# Dos\n\nContenido anterior.\n"
    document = Document(course_id=course["id"], relative_path="input/apuntes/apuntes.md",
                        content_hash=content_hash(source, settings))
    session.add(document)
    session.flush()
    chunk = DocumentChunk(document_id=document.id, ordinal=0, heading_path="Uno",
                          content="Contenido estable.", content_hash=content_hash("Contenido estable.", settings))
    session.add(chunk)
    session.flush()
    question = Question(course_id=course["id"], chunk_id=chunk.id, payload=dict(PAYLOAD))
    job = Job(type="generate_questions", profile="generate", course_id=course["id"], chunk_id=chunk.id,
              payload={"content": chunk.content, "heading_path": "Uno", "language": "es"})
    session.add_all([question, job])
    session.commit()
    upload(client, source.replace("Contenido anterior.", "Contenido nuevo."))
    session.expire_all()
    assert session.get(DocumentChunk, chunk.id).content == "Contenido estable."
    assert session.get(Question, question.id).status == "active"
    assert session.get(Job, job.id).invalidated_at is None
    from flashback_core.models import QueueControl
    session.add(QueueControl(id=1, mode="drain")); session.commit()
    claimed = client.post("/jobs/claim", headers=headers("worker"), json={"worker_id": "w"}).json()["job"]
    assert claimed["job_id"] == job.id and "journal" in claimed["input"]
    question_out = {**PAYLOAD, "distractors": PAYLOAD["distractors"] + ["Lista", "Grafo"], "kind": "concept", "difficulty": 1}
    response = client.post(f"/jobs/{job.id}/result", headers=headers("worker"), json={
        "worker_id": "w", "output": {"questions": [question_out], "skipped_reason": None, "journal_entry": "ok"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "accepted"


def test_unchanged_legacy_document_can_recover_lost_content(client, session, settings):
    from flashback_core.models import Document, DocumentChunk
    from flashback_core.services.ingest import content_hash
    from tests.conftest import make_course
    from tests.helpers import upload

    settings.chunk_min_tokens = 0
    course = make_course(client)
    source = '# Fuente\n\nTexto [ref].\n\n[ref]: /ruta "Nombre"\n'
    document = Document(course_id=course["id"], relative_path="input/apuntes/apuntes.md",
                        content_hash=content_hash(source, settings))
    document.chunker_version = 1
    session.add(document)
    session.flush()
    session.add(DocumentChunk(document_id=document.id, ordinal=0, heading_path="Fuente",
                              content="Texto [ref].", content_hash=content_hash("Texto [ref].", settings)))
    session.commit()
    upload(client, source)
    session.expire_all()
    current = [chunk for chunk in session.get(Document, document.id).chunks if chunk.retired_at is None]
    assert any('[ref]: /ruta "Nombre"' in chunk.content for chunk in current)
    assert session.get(Document, document.id).chunker_version == 2


def test_physical_line_endings_and_unicode_separators_preserve_text(settings):
    settings.chunk_min_tokens = 0
    chunks = chunk_markdown("Inicial\u2028literal.\r\n\r\n# Título\r\n\r\n    código\r\n", settings)
    assert chunks[0].content == "Inicial\u2028literal."
    assert chunks[1].content == "    código"
