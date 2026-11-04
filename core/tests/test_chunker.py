"""Comprueba conservación, límites y contexto de los fragmentos."""

from collections import Counter
from pathlib import Path
import random

import pytest

from flashback_core.services.chunker import chunk_markdown, estimate_tokens


def nonempty_lines(value):
    return [line for line in value.splitlines() if line.strip()]


@pytest.mark.parametrize("minimum, maximum", [(0, 15), (150, 700), (20, 35)])
def test_generated_markdown_preserves_body_and_every_heading(settings, minimum, maximum):
    settings.chunk_min_tokens, settings.chunk_max_tokens = minimum, maximum
    rng = random.Random(20261017)
    blocks = ["Texto inicial con **énfasis**.", "    código indentado\n    print('literal')",
              "```python\n# título dentro del código\n\nx = 1\n```", "- uno\n  - anidado\n\n- dos",
              "| Columna | Valor |\n| --- | --- |\n| fila | 42 |", "$$\nx^2 + y^2\n\n= z^2\n$$",
              "> # Encabezado citado\n>\n> contenido de la cita", "[ref]: /ruta \"Título\""]
    for case in range(30):
        selected = rng.sample(blocks, len(blocks))
        titles = [f"Apartado {case}-{index}" for index in range(len(selected))]
        markdown = "# Raíz\n\n" + "\n\n".join(f"## {title}\n\n{body}" for title, body in zip(titles, selected))
        chunks = chunk_markdown(markdown, settings)
        representation = "\n".join(c.heading_path + "\n" + c.content for c in chunks)
        actual = Counter(line for c in chunks for line in nonempty_lines(c.content) if not line.startswith("## Apartado "))
        assert actual == Counter(line for block in selected for line in nonempty_lines(block))
        assert all(title in representation for title in ["Raíz", *titles])


@pytest.mark.parametrize("body", ["```markdown\n# código\n\nlínea intermedia\n```",
    "    línea de código\n\n    otra línea indentada", "| A | B |\n| --- | --- |\n| uno | dos |",
    "$$\na + b\n\n+ c\n$$", "\\[\nx + y\n\n+ z\n\\]"])
def test_large_blocks_remain_intact(settings, body):
    settings.chunk_min_tokens, settings.chunk_max_tokens = 0, 5
    chunks = chunk_markdown(f"# Fuente\n\nAntes.\n\n{body}\n\nDespués.\n", settings)
    assert any(body in chunk.content for chunk in chunks)


def test_siblings_merge_and_parts_are_numbered(settings):
    settings.chunk_min_tokens, settings.chunk_max_tokens = 30, 80
    markdown = "# Padre\n\n## Uno\n\nCuerpo uno.\n\n## Dos\n\nCuerpo dos.\n\n## Grande\n\n" + "\n\n".join("texto " * 35 for _ in range(3))
    chunks = chunk_markdown(markdown, settings)
    assert chunks[0].heading_path == chunks[0].parent_path == "Padre"
    assert "## Uno" in chunks[0].content and "## Dos" in chunks[0].content
    assert [(c.part, c.parts) for c in chunks[1:]] == [(1, 3), (2, 3), (3, 3)]


def test_demo_distribution_and_sections(settings):
    path = Path(__file__).resolve().parents[2] / "fixtures/demo-ia/apuntes_inteligencia_artificial.md"
    chunks = chunk_markdown(path.read_text(), settings)
    small = sum(estimate_tokens(c.content) < settings.chunk_min_tokens for c in chunks)
    # ningún fragmento es solo encabezados: todos tienen al menos una línea de cuerpo
    assert all(any(l.strip() and not l.lstrip().startswith("#") for l in c.content.splitlines()) for c in chunks)
    assert all(estimate_tokens(c.content) <= settings.chunk_max_tokens for c in chunks)
    assert small / len(chunks) <= .15, f"{small}/{len(chunks)} fragmentos pequeños"


def test_generation_context_and_active_limit(session, settings, embedder):
    from flashback_core.models import Course, Job, Question
    from flashback_core.services.generation import generate_more, generation_payload
    from flashback_core.services.ingest import ingest_document

    settings.chunk_min_tokens = 0
    settings.question_max_active_per_chunk = 1
    course = Course(slug="contexto", name="Contexto", description="")
    session.add(course)
    session.commit()
    markdown = ("# Raíz\n\nIntroducción de raíz.\n\n## Uno\n\nIntroducción del padre.\n\n"
                "### A\n\nTexto A.\n\n### B\n\nTexto B.\n\n## Dos\n\n### C\n\nTexto C.")
    document, _ = ingest_document(session, course, "input/apuntes/a.md", markdown, settings, embedder)
    chunks = {c.heading_path: c for c in document.chunks if c.retired_at is None}
    a, b = (chunks[f"Raíz > Uno > {name}"] for name in ("A", "B"))
    c = chunks["Raíz > Dos > C"]
    pa, pb, pc = (generation_payload(session, document, item, settings) for item in (a, b, c))
    assert pa["background_before"] == "" and pa["background_after"] == "Texto B."
    assert pb["background_before"] == "Texto A." and pb["background_after"] == ""
    assert pc["background_before"] == "" and pc["background_after"] == ""
    assert pa["parent_intro"] == "Introducción del padre."
    assert (pa["part"], pa["parts"]) == (1, 1)
    session.add(Question(course_id=course.id, chunk_id=a.id, payload={"statement": "x"}, status="active"))
    session.flush()
    jobs = generate_more(session, document, settings, 100)
    assert a.id not in {session.get(Job, job_id).chunk_id for job_id in jobs}


def test_long_prose_splits_without_losing_characters(settings):
    settings.chunk_min_tokens, settings.chunk_max_tokens = 0, 30
    body = "una frase larga con palabras " * 30
    chunks = chunk_markdown("# Título\n\n" + body, settings)
    assert len(chunks) > 1
    assert all(estimate_tokens(c.content) <= settings.chunk_max_tokens for c in chunks)
    assert "".join(c.content for c in chunks) == body
    assert [c.part for c in chunks] == list(range(1, len(chunks) + 1))
