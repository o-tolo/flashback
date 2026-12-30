"""Vectorización por lotes pequeños de los fragmentos pendientes (tras `reindex-embeddings`, en CPU)."""
import pytest
from sqlalchemy import select, text

from flashback_core.cli import embed_pending
from flashback_core.models import Document, DocumentChunk
from flashback_core.services.pending_embeddings import retry_chunks
from tests.conftest import NOTES_MD
from tests.helpers import setup_document


class Counting:
    """Cliente simulado que cuenta peticiones y puede apagarse tras N lotes."""

    def __init__(self, inner, fail_after=None):
        self.inner, self.fail_after, self.calls = inner, fail_after, []

    def embed(self, texts, kind="document"):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            return None
        self.calls.append(len(texts))
        return self.inner.embed(texts, kind)


@pytest.fixture
def pending_doc(client, session, settings, embedder):
    embedder.up = False  # el servicio está apagado al ingerir: los fragmentos quedan sin vector
    document = setup_document(client, session, settings, NOTES_MD)
    assert all(c.embedded_at is None for c in document.chunks)
    embedder.up = True
    return document


def vectors(session):
    return {row[0] for row in session.execute(text("SELECT rowid FROM vec_chunks"))}


def test_chunks_are_embedded_in_small_requests(session, settings, embedder, pending_doc):
    settings.embedding_batch = 2
    client = Counting(embedder)
    stats = retry_chunks(session, settings, client)
    session.commit()
    total = len(pending_doc.chunks)
    assert stats == {"embedded": total, "pending": 0} and max(client.calls) <= 2 and sum(client.calls) == total
    assert vectors(session) == {c.id for c in pending_doc.chunks} and all(c.embedded_at is not None for c in pending_doc.chunks)
    assert retry_chunks(session, settings, client) == {"embedded": 0, "pending": 0}  # idempotente


def test_a_service_failure_keeps_what_was_done_and_reports_the_rest(session, settings, embedder, pending_doc):
    settings.embedding_batch = 1
    stats = retry_chunks(session, settings, Counting(embedder, fail_after=1))
    session.commit()
    assert stats["embedded"] == 1 and stats["pending"] == len(pending_doc.chunks) - 1
    assert len(vectors(session)) == 1
    assert retry_chunks(session, settings, embedder)["pending"] == 0  # al volver el servicio se completa


def test_retired_chunks_and_deleted_documents_are_skipped(session, settings, embedder, pending_doc):
    first = pending_doc.chunks[0]
    first.retired_at = first.created_at
    session.commit()
    assert retry_chunks(session, settings, embedder)["embedded"] == len(pending_doc.chunks) - 1
    other = session.scalars(select(DocumentChunk).where(DocumentChunk.id == first.id)).one()
    assert other.embedded_at is None
    pending_doc.deleted_at = first.created_at
    for chunk in pending_doc.chunks:
        chunk.embedded_at = None
    session.execute(text("DELETE FROM vec_chunks"))
    session.commit()
    assert retry_chunks(session, settings, embedder) == {"embedded": 0, "pending": 0}


def test_cli_embeds_everything_in_batches_and_reports_progress(settings, session, embedder, pending_doc):
    settings.embedding_batch = 3
    lines = []
    assert embed_pending(settings, embedder=Counting(embedder), out=lines.append) == 0
    session.expire_all()
    assert all(c.embedded_at is not None for c in session.scalars(select(DocumentChunk)))
    assert lines[-1].startswith(f"Listo: {len(pending_doc.chunks)} fragmentos")


def test_cli_stops_with_an_error_when_the_service_is_down(settings, session, embedder, pending_doc):
    lines = []
    assert embed_pending(settings, embedder=Counting(embedder, fail_after=0), out=lines.append) == 1
    assert "no responde" in lines[-1] and str(len(pending_doc.chunks)) in lines[-1]


def test_cli_embeds_every_pending_question_not_just_the_first_batch(settings, session, embedder, pending_doc):
    from flashback_core.models import Question, QuestionState
    from uuid import UUID
    settings.embedding_retry_batch = 2
    for number in range(5):
        question = Question(id=str(UUID(int=number + 1)), course_id=pending_doc.course_id, chunk_id=pending_doc.chunks[0].id, status="active", type="mcq",
                            payload={"statement": f"¿Pregunta {number}?", "answer": "Sí", "distractors": ["No", "Quizá", "Nunca", "Jamás", "Tal vez"],
                                     "explanation": "Porque sí, y además se explica con detalle suficiente para pasar la validación."})
        question.state = QuestionState()
        session.add(question)
    session.commit()
    lines = []
    assert embed_pending(settings, embedder=Counting(embedder), out=lines.append) == 0
    session.expire_all()
    assert all(q.embedded_at is not None for q in session.scalars(select(Question)))
    assert lines[-1].endswith("5 preguntas vectorizados.")


def test_doctor_counts_an_http_error_from_the_embedding_server_as_up(settings, capsys, monkeypatch):
    import flashback_core.cli as cli
    from urllib.error import HTTPError

    def answer(url, timeout=None):
        raise HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(cli, "urlopen", answer)
    cli.doctor(settings)
    assert "Embeddings: responde (HTTP 404)" in capsys.readouterr().out.replace("✓ ", "")
