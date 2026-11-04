import io

from sqlalchemy import select

from flashback_core.models import Document, DocumentChunk, Job, Question
from tests.conftest import NOTES_MD, headers, make_course


def _upload(client, slug, content: str, filename="apuntes.md"):
    return client.post(
        f"/courses/{slug}/documents",
        files={"file": (filename, io.BytesIO(content.encode()), "text/markdown")},
        headers=headers("admin"),
    )


def test_upload_ingiere_inmediatamente(client, session, settings):
    settings.chunk_min_tokens = 0
    make_course(client)
    resp = _upload(client, "grafos", NOTES_MD)
    assert resp.status_code == 201, resp.text
    assert resp.json()["outcome"] == "new"
    assert resp.json()["chunks"] >= 3

    chunks = session.scalars(select(DocumentChunk)).all()
    assert any("Recorridos > BFS" in c.heading_path for c in chunks)
    # servicio de embeddings apagado → vectorización diferida
    assert all(c.embedded_at is None for c in chunks)


def test_upload_idempotente(client, session):
    make_course(client)
    _upload(client, "grafos", NOTES_MD)
    resp = _upload(client, "grafos", NOTES_MD)
    assert resp.json()["outcome"] == "unchanged"
    assert len(session.scalars(select(Document)).all()) == 1


def test_edicion_suspende_preguntas_de_chunks_desaparecidos(client, session, settings):
    settings.chunk_min_tokens = 0
    make_course(client)
    doc = _upload(client, "grafos", NOTES_MD).json()
    chunk = session.scalars(
        select(DocumentChunk).where(DocumentChunk.heading_path.like("%BFS%"))
    ).first()
    q = Question(course_id=doc["id"], chunk_id=chunk.id,
                 payload={"statement": "¿Complejidad BFS?", "answer": "O(V+E)",
                          "distractors": [], "explanation": ""})
    session.add(q)
    session.commit()

    edited = NOTES_MD.replace("BFS recorre el grafo por niveles", "BFS cambiado")
    _upload(client, "grafos", edited)
    session.expire_all()
    assert session.get(Question, q.id).status == "suspended"


def test_rescan_detecta_archivos_copiados(client, session, settings):
    make_course(client)
    target = settings.courses_dir / "grafos" / "input" / "apuntes" / "manual.md"
    target.write_text(NOTES_MD)

    resp = client.post("/admin/rescan", headers=headers("admin"))
    assert resp.status_code == 200
    assert resp.json()["documents_new"] == 1
    # segundo rescan: idempotente
    resp = client.post("/admin/rescan", headers=headers("admin"))
    assert resp.json()["documents_new"] == 0


def test_rescan_archivo_borrado_suspende_y_conserva_documento(client, session, settings):
    make_course(client)
    doc = _upload(client, "grafos", NOTES_MD).json()
    chunk = session.scalars(select(DocumentChunk)).first()
    q = Question(course_id=doc["id"], chunk_id=chunk.id,
                 payload={"statement": "s", "answer": "a",
                          "distractors": [], "explanation": ""})
    session.add(q)
    session.commit()

    (settings.courses_dir / "grafos" / "input" / "apuntes" / "apuntes.md").unlink()
    resp = client.post("/admin/rescan", headers=headers("admin"))
    assert resp.json()["documents_gone"] == 1
    session.expire_all()
    assert session.get(Question, q.id).status == "suspended"
    assert session.get(Question, q.id).chunk_id == chunk.id
    assert session.get(Document, doc["id"]).deleted_at is not None


def test_generacion_manual_encola_con_prioridad(client, session, settings):
    make_course(client)
    doc = _upload(client, "grafos", NOTES_MD).json()

    resp = client.post("/generation", json={"document_ids": [doc["id"]]},
                       headers=headers("admin"))
    enqueued = resp.json()["enqueued"]
    assert enqueued == doc["chunks"]
    jobs = session.scalars(select(Job)).all()
    assert all(j.type == "generate_questions" for j in jobs)
    assert all(j.priority == settings.priority_manual for j in jobs)
    assert all("content" in j.payload and "language" in j.payload for j in jobs)

    resp = client.post("/generation", json={"document_ids": [doc["id"]]},
                       headers=headers("admin"))
    assert resp.json()["enqueued"] == 0  # no duplica trabajos pendientes
