"""Pruebas de extremo a extremo de Fuentes y extracción sin pérdida."""
from io import BytesIO

import pytest
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from PIL import Image
from sqlalchemy import select, text

from flashback_core.models import Course
from flashback_core.services.extractors.pdf import PDFExtractor
from flashback_core.services.sources import search_reference_units, split_source_units
from tests.conftest import headers, make_course


def synthetic_pdf(scanned=False):
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(612, 792))
    if scanned:
        image = Image.new("RGB", (200, 200), "white")
        pdf.drawImage(ImageReader(image), 80, 300, 200, 200)
        pdf.showPage()
    else:
        pages = [
            ["Capítulo uno", "Un párrafo suficientemente largo con información útil para comprobar la extracción del texto,", "incluye una palabra parti-", "da y sigue hasta el final de esta página sin terminar"],
            ["la frase que empezó antes continúa aquí hasta cerrarse con una oración completa.", "Segundo apartado", "Otro párrafo extenso explica el material para asegurar que la página contiene más de cien", "caracteres y también continúa en la página siguiente sin punto final"],
            ["para que el extractor enlace este segundo párrafo correctamente y conserve toda la información.", "Elemento    Valor", "Alfa        Uno", "Beta        Dos", "Una frase adicional permite superar el umbral mínimo de texto en esta página."]]
        for index, lines in enumerate(pages, 1):
            pdf.setFont("Helvetica", 9)
            pdf.drawString(40, 760, "CABECERA REPETIDA")
            pdf.drawString(40, 30, f"Página {index}")
            y = 700
            for line in lines:
                pdf.setFont("Helvetica-Bold" if line in ("Capítulo uno", "Segundo apartado") else "Helvetica", 16 if line == "Capítulo uno" else 13 if line == "Segundo apartado" else 10)
                pdf.drawString(40, y, line)
                y -= 22
            if index == 3:
                pdf.grid([40, 120, 200], [470, 490, 510, 530])
                pdf.setFont("Helvetica", 10)
                for row, cells in enumerate((("Elemento", "Valor"), ("Alfa", "Uno"), ("Beta", "Dos"))):
                    for col, cell in enumerate(cells):
                        pdf.drawString(45 + 80 * col, 515 - 20 * row, cell)
            pdf.showPage()
    pdf.save()
    return output.getvalue()


@pytest.mark.parametrize("value", [
    "# Título\n\nUn texto.\n\n## Uno\nHola\n\n## Dos\nAdiós\n",
    "---\ntitle: Ejemplo\n---\n\n# A\n\n" + ("palabra " * 200),
    "# A\n\n```python\n" + ("print(1)\n" * 80) + "```\n\n$$\n" + ("x+y\\\\\n" * 80) + "$$\n",
    "# Tabla\n\n| A | B |\n|---|---|\n" + "| 1 | 2 |\n" * 90 + "\nfin\n",
    "Introducción\n\n" + "X" * 2000 + "\n\n# Vacío\n\n## Último\nTexto final.",
])
def test_units_preserve_every_character(value):
    units = split_source_units(value, max_tokens=30, min_tokens=10)
    assert "".join(unit.content for unit in units) == value
    assert sum("```python" in u.content and "```\n" in u.content for u in units) == (1 if "```python" in value else 0)
    if "|---|---|" in value:
        assert sum("| 1 | 2 |" in u.content for u in units) == 1


def test_pdf_extraction(tmp_path):
    path = tmp_path / "text.pdf"
    path.write_bytes(synthetic_pdf())
    result = PDFExtractor().extract(path)
    assert result.status == "ok"
    assert "CABECERA REPETIDA" not in result.markdown
    assert "Página 1" not in result.markdown
    assert "partida" in result.markdown
    assert "terminar la frase" in result.markdown
    assert "final para que" in result.markdown
    assert "# Capítulo uno" in result.markdown and "## Segundo apartado" in result.markdown
    assert "| Elemento | Valor |" in result.markdown
    assert len(result.pages) == 3
    path.write_bytes(synthetic_pdf(True))
    rejected = PDFExtractor().extract(path)
    assert rejected.status == "rejected" and "no_text_layer" in rejected.warnings[0]


def test_api_sources_and_reference_search(client, session, embedder):
    make_course(client)
    admin = headers("admin")
    def upload(name, content, role):
        return client.post("/courses/grafos/sources", headers=admin, data={"role": role}, files={"file": (name, content)})
    base = upload("base.md", b"# Base\n\nMaterial de estudio.", "base")
    assert base.status_code == 201, base.text
    assert base.json()["unit_count"] == 1
    assert upload("copia.md", b"# Base\n\nMaterial de estudio.", "reference").json()["outcome"] == "duplicate"
    reference = upload("texto.pdf", synthetic_pdf(), "reference")
    assert reference.status_code == 201, reference.text
    assert reference.json()["extract_status"] == "ok"
    scanned = upload("imagen.pdf", synthetic_pdf(True), "reference")
    assert scanned.status_code == 201, scanned.text
    assert scanned.json()["error"]["code"] == "no_text_layer"
    assert scanned.json()["unit_count"] == 0
    assert len(client.get("/courses/grafos/sources", headers=admin).json()["sources"]) == 3
    detail = client.get(f"/sources/{reference.json()['id']}", headers=admin).json()
    assert detail["units"] and detail["units"][0]["page_start"] == 1
    course = session.scalar(select(Course).where(Course.slug == "grafos"))
    found = search_reference_units(session, course.id, "información", 5, embedder)
    assert found and all(unit.source.role == "reference" for unit in found)
    assert client.delete(f"/sources/{reference.json()['id']}", headers=admin).status_code == 200
    assert session.execute(text("SELECT COUNT(*) FROM fts_units")).scalar() == 0
    assert client.post("/courses/grafos/sources", headers=admin, data={"role":"base"}, files={"file":("otro.exe", b"x")}).json()["error"]["code"] == "unsupported_media"


def test_reference_vectors_are_deferred_retried_and_deleted(client, session, embedder):
    from flashback_core.services.sources import retry_source_embeddings
    make_course(client)
    response = client.post("/courses/grafos/sources", headers=headers("admin"), data={"role": "reference"}, files={"file": ("ref.txt", b"Informacion de referencia compartida.")})
    assert response.status_code == 201
    unit = client.get(f"/sources/{response.json()['id']}", headers=headers("admin")).json()["units"][0]
    assert unit["embedded_at"] is None
    embedder.up = True
    assert retry_source_embeddings(session, embedder) == 1
    session.commit()
    course = session.scalar(select(Course).where(Course.slug == "grafos"))
    assert search_reference_units(session, course.id, "consulta distante", 5, embedder)
    session.rollback()
    assert client.delete(f"/sources/{response.json()['id']}", headers=headers("admin")).status_code == 200
    assert session.execute(text("SELECT COUNT(*) FROM vec_units")).scalar() == 0


def test_sources_ui_cookie_csrf_and_multiple_files(client):
    from tests.test_ui_smoke import csrf
    make_course(client)
    assert client.get("/ui/sources", follow_redirects=False).status_code == 303
    login = client.get("/ui/login")
    client.post("/ui/login", data={"csrf": csrf(login), "token": "tok-admin"}, follow_redirects=False)
    page = client.get("/ui/sources?course=grafos")
    assert page.status_code == 200 and "Subir fuentes" in page.text
    files = [("files", ("a.md", b"# Uno\n\nTexto uno.")), ("files", ("b.txt", b"Texto dos."))]
    assert client.post("/ui/sources/upload", data={"csrf": "incorrecto", "course": "grafos", "role": "base"}, files=files).status_code == 403
    response = client.post("/ui/sources/upload", data={"csrf": csrf(page), "course": "grafos", "role": "base"}, files=files, follow_redirects=True)
    assert response.status_code == 200 and "2 nuevas" in response.text
    assert "a.md" in response.text and "b.txt" in response.text
