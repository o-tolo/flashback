"""Humo H0: la demo de IA se sube, se trocea y se indexa sin Worker."""

from pathlib import Path

from sqlalchemy import select

from flashback_core.models import Document, DocumentChunk
from tests.conftest import headers, make_course

DEMO = Path(__file__).resolve().parents[2] / "fixtures" / "demo-ia" / "apuntes_inteligencia_artificial.md"


def test_demo_ia_upload_and_chunking_without_worker(client, session):
    make_course(client)
    response = client.post("/courses/grafos/documents", headers=headers("admin"),
                           files={"file": (DEMO.name, DEMO.read_bytes(), "text/markdown")})
    assert response.status_code == 201, response.text
    document = session.get(Document, response.json()["id"])
    chunks = session.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document.id,
                                                         DocumentChunk.retired_at.is_(None))).all()
    assert len(chunks) > 20
    assert all(c.content.strip() for c in chunks)
