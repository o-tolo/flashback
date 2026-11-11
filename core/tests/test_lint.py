"""Reglas estáticas y endpoints de lint."""

import pytest

from flashback_core.services.lint import lint_markdown
from tests.conftest import headers, make_course
from tests.helpers import upload

HEADER = "---\ntitle: Ejemplo\nlanguage: es\n---\n"


@pytest.mark.parametrize("rule, markdown, severity", [
    ("L01", "# Título\n\nTexto.", "error"),
    ("L02", HEADER + "# Título\n\n### Salto\n\nTexto.", "error"),
    ("L03", HEADER + "# Título\n\n" + "a" * 4500, "warn"),
    ("L04", HEADER + "# Título\n\nBreve.", "warn"),
    ("L05", HEADER + "# Título\n", "error"),
    ("L06", HEADER + "# Título\n\nComo vimos antes.", "warn"),
    ("L07", HEADER + "# Título\n\n![imagen](x)", "error"),
    ("L08", HEADER + "# Introducción\n\nTexto.", "warn"),
    ("L09", HEADER + "# Título\n\nBreve.", "warn"),
    ("L10", HEADER + "# Título\n\n```\n" + "a" * 3000 + "\n```", "warn"),
    ("L11", HEADER + "# Título\n\nEn este capítulo veremos algo.", "warn"),
    ("L12", HEADER + "# Título\n\nLa fórmula $x sigue.", "warn"),
])
def test_rules(settings, rule, markdown, severity):
    result = lint_markdown(markdown, settings)
    issues = [issue for section in result["sections"] for issue in section["issues"]]
    assert any(issue["id"] == rule and issue["severity"] == severity for issue in issues)


def test_clean_document(settings):
    text = HEADER + "# Algoritmos\n\n" + "El algoritmo procesa datos y produce resultados verificables. " * 15
    assert lint_markdown(text, settings)["lint_status"] == "ok"


def test_lint_endpoints_and_ingestion(client, session):
    make_course(client)
    text = HEADER + "# Algoritmos\n\n" + "El algoritmo procesa datos y produce resultados verificables. " * 15
    data = upload(client, text)
    report = client.get(f"/documents/{data['id']}/lint", headers=headers("review"))
    assert report.status_code == 200 and report.json()["lint_status"] == "ok"
    assert client.post("/lint", json={"markdown": text}, headers=headers("review")).json() == report.json()
    assert client.get("/documents/99999/lint", headers=headers("review")).json()["error"]["code"] == "document_not_found"
    assert client.post("/lint", json={"markdown": text}, headers=headers("worker")).status_code == 403
    from flashback_core.models import Document
    document = session.get(Document, data["id"])
    assert (document.title, document.language, document.lint_status) == ("Ejemplo", "es", "ok")
    assert "title:" not in "\n".join(c.content for c in document.chunks)


def test_math_delimiters_ignore_code_and_balanced_formulas(settings):
    source = HEADER + "# Matemáticas\n\n" + "Las fórmulas $x$ y $$y$$ son válidas. " * 25 + "\n\n```\n$ sin pareja en código\n```"
    issues = [issue["id"] for section in lint_markdown(source, settings)["sections"] for issue in section["issues"]]
    assert "L12" not in issues


def test_a_long_section_is_only_a_warning_because_it_is_split_automatically(settings):
    from flashback_core.services.chunker import chunk_markdown, estimate_tokens

    paragraphs = "\n\n".join("El algoritmo procesa datos y produce resultados verificables. " * 12 for _ in range(12))
    text = HEADER + "# Algoritmos\n\n" + paragraphs
    assert estimate_tokens(paragraphs) > 1.5 * settings.chunk_max_tokens
    result = lint_markdown(text, settings)
    assert result["lint_status"] == "warn"
    assert any(i["id"] == "L03" and i["severity"] == "warn" for s in result["sections"] for i in s["issues"])
    chunks = chunk_markdown(text, settings)
    assert len(chunks) > 1 and all(estimate_tokens(c.content) <= settings.chunk_max_tokens for c in chunks)
