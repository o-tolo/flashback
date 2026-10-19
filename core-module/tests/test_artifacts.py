"""Resultados HTTP reales y proyección transaccional/reparable de Markdown."""

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db import make_engine
from app.models import Course, Document, GeneratedArtifact, Job, utcnow
from app.services import artifacts, projection
from app.services.artifacts import repair_artifacts, store_artifact
from tests.conftest import headers

TYPES = ("summarize_document", "update_scratchpad")
MARKDOWN = "# Resumen\n\nÁrboles y grafos.\n"


@pytest.fixture
def source(session):
    course = Course(slug="artefactos", name="Artefactos")
    session.add(course)
    session.flush()
    document = Document(course_id=course.id, relative_path="input/apuntes/tema.md",
                        content_hash="a" * 64)
    session.add(document)
    session.commit()
    return course, document


def _job(session, source, job_type, **kwargs):
    course, document = source
    values = dict(type=job_type, course_id=course.id, status="claimed", attempts=1,
                  claimed_by="worker", payload={"document_id": document.id,
                                                "content_hash": document.content_hash}
                  if job_type == "summarize_document" else {})
    values.update(kwargs)
    job = Job(**values)
    session.add(job)
    session.commit()
    return job


def _post(client, job, result):
    return client.post(f"/jobs/{job.id}/result", headers=headers("worker"),
                       json={"worker_id": "worker", "result": result})


def _relative(source, job_type):
    return (f"output/summaries/{source[1].id}/summary.md" if job_type == "summarize_document"
            else "output/scratchpad/course.md")


def _path(settings, source, job_type):
    return settings.courses_dir / source[0].slug / _relative(source, job_type)


@pytest.mark.parametrize("job_type", TYPES)
@pytest.mark.parametrize("fields", [("markdown",), ("text",), ("markdown", "text")])
def test_result_publishes_after_commit_and_repetition_is_noop(
        client, app, session, settings, source, monkeypatch, job_type, fields):
    job = _job(session, source, job_type)
    target = _path(settings, source, job_type)
    writes = []
    atomic_write = artifacts._atomic_write

    def verify_committed(path, content):
        with Session(app.state.engine) as reader:
            artifact = reader.scalar(select(GeneratedArtifact))
            assert artifact.content == MARKDOWN and artifact.projection_dirty
            assert reader.get(Job, job.id).status == "done"
        assert not target.exists()
        writes.append(path)
        atomic_write(path, content)

    monkeypatch.setattr(artifacts, "_atomic_write", verify_committed)
    response = _post(client, job, dict.fromkeys(fields, MARKDOWN))
    assert response.status_code == 200, response.text
    outcome = response.json()["outcome"]
    assert response.json()["status"] == "done"
    assert outcome["relative_path"] == _relative(source, job_type)
    assert writes == [target]
    assert target.read_text(encoding="utf-8") == MARKDOWN
    session.expire_all()
    artifact = session.get(GeneratedArtifact, outcome["artifact_id"])
    assert artifact.course_id == source[0].id
    assert artifact.document_id == (source[1].id if job_type == "summarize_document" else None)
    assert not artifact.projection_dirty and artifact.projection_error is None
    inode = target.stat().st_ino
    repeat = _post(client, job, {"markdown": "cambio", "text": "contradictorio"})
    assert repeat.json() == {"status": "already_done"}
    assert target.stat().st_ino == inode and len(writes) == 1
    assert len(session.scalars(select(GeneratedArtifact)).all()) == 1


@pytest.mark.parametrize("job_type", TYPES)
def test_new_job_updates_same_artifact_and_canonical_path(
        client, session, settings, source, job_type):
    first = _post(client, _job(session, source, job_type), {"markdown": MARKDOWN})
    assert first.status_code == 200, first.text
    first_outcome = first.json()["outcome"]
    second = _post(client, _job(session, source, job_type), {
        "text": "# Actualizado\n", "relative_path": "../../escape.md", "path": "/tmp/escape.md",
    })
    assert second.status_code == 200, second.text
    assert second.json()["outcome"] == first_outcome
    assert _path(settings, source, job_type).read_text() == "# Actualizado\n"
    session.expire_all()
    assert len(session.scalars(select(GeneratedArtifact)).all()) == 1
    assert session.get(GeneratedArtifact, first_outcome["artifact_id"]).content == "# Actualizado\n"


@pytest.mark.parametrize("job_type", TYPES)
def test_store_flush_and_rollback_leave_no_file_or_row(app, session, settings, source, job_type):
    job = _job(session, source, job_type)
    outcome = store_artifact(session, job, {"markdown": MARKDOWN}, settings)
    artifact = session.get(GeneratedArtifact, outcome["artifact_id"])
    assert artifact.content == MARKDOWN and artifact.projection_dirty
    assert not _path(settings, source, job_type).parent.exists()
    with Session(app.state.engine) as reader:
        assert reader.scalars(select(GeneratedArtifact)).all() == []
    session.rollback()
    session.commit()  # Una transacción posterior no debe publicar intenciones descartadas.
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not _path(settings, source, job_type).parent.exists()


@pytest.mark.parametrize("job_type", TYPES)
def test_failed_http_commit_rolls_back_job_and_artifact(
        client, session, settings, source, job_type):
    job = _job(session, source, job_type)

    def fail_commit(current):
        if any(isinstance(row, Job) and row.status == "done" for row in current.dirty):
            raise OperationalError("COMMIT", {}, OSError("commit I/O failure"))

    event.listen(Session, "before_commit", fail_commit)
    try:
        with pytest.raises(OperationalError, match="commit I/O failure"):
            _post(client, job, {"markdown": MARKDOWN})
    finally:
        event.remove(Session, "before_commit", fail_commit)
    session.expire_all()
    assert session.get(Job, job.id).status == "claimed"
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not _path(settings, source, job_type).parent.exists()


@pytest.mark.parametrize("nested_commit", [False, True])
@pytest.mark.parametrize("outer_commit", [False, True])
def test_savepoint_never_publishes_before_outer_commit(
        session, settings, source, nested_commit, outer_commit):
    job = _job(session, source, "update_scratchpad")
    session.execute(text("BEGIN IMMEDIATE"))
    nested = session.begin_nested()
    store_artifact(session, job, {"markdown": MARKDOWN}, settings)
    if nested_commit:
        nested.commit()
    else:
        nested.rollback()
    target = _path(settings, source, job.type)
    assert not target.parent.exists()
    if outer_commit:
        session.commit()
    else:
        session.rollback()
    session.commit()
    expected = nested_commit and outer_commit
    assert target.exists() is expected
    assert len(session.scalars(select(GeneratedArtifact)).all()) == int(expected)
    if expected:
        assert target.read_text() == MARKDOWN


def test_nested_rollback_preserves_projection_staged_before_savepoint(session, settings, source):
    job = _job(session, source, "update_scratchpad")
    store_artifact(session, job, {"markdown": "# Exterior"}, settings)
    with session.begin_nested() as nested:
        store_artifact(session, job, {"markdown": "# Descartado"}, settings)
        nested.rollback()
    assert not _path(settings, source, job.type).exists()
    session.commit()
    assert _path(settings, source, job.type).read_text() == "# Exterior"
    assert session.scalar(select(GeneratedArtifact)).content == "# Exterior"


@pytest.mark.parametrize("job_type", TYPES)
@pytest.mark.parametrize("existing", [False, True])
def test_replace_failure_survives_restart_and_repairs(
        client, app, session, settings, source, monkeypatch, job_type, existing):
    target = _path(settings, source, job_type)
    if existing:
        response = _post(client, _job(session, source, job_type), {"markdown": "# Anterior"})
        assert response.status_code == 200, response.text
    job = _job(session, source, job_type)

    def broken_replace(temporary, path):
        assert path == target
        assert temporary.read_text(encoding="utf-8") == MARKDOWN
        if existing:
            assert path.read_text() == "# Anterior"
        else:
            assert not path.exists()
        raise OSError("replace: disco no disponible")

    with monkeypatch.context() as patch:
        patch.setattr(projection.os, "replace", broken_replace)
        response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 200, response.text
    artifact_id = response.json()["outcome"]["artifact_id"]
    session.expire_all()
    artifact = session.get(GeneratedArtifact, artifact_id)
    assert artifact.projection_dirty and "disco no disponible" in artifact.projection_error
    assert artifact.content == MARKDOWN
    assert session.get(Job, job.id).status == "done"
    assert list(target.parent.glob(f".{target.name}.*")) == []
    assert _post(client, job, {"markdown": "tardío"}).json() == {"status": "already_done"}
    if existing:
        assert target.read_text() == "# Anterior"
    else:
        assert not target.exists()
    session.close()
    app.state.engine.dispose()
    restarted = make_engine(settings)
    try:
        assert repair_artifacts(restarted, settings) == {"projected": 1, "failed": 0}
        assert target.read_text(encoding="utf-8") == MARKDOWN
        with Session(restarted) as reader:
            artifact = reader.get(GeneratedArtifact, artifact_id)
            assert not artifact.projection_dirty and artifact.projection_error is None
            assert reader.get(Job, job.id).status == "done"
        assert repair_artifacts(restarted, settings) == {"projected": 0, "failed": 0}
    finally:
        restarted.dispose()


@pytest.mark.parametrize("job_type", TYPES)
@pytest.mark.parametrize("invalid", [
    {}, {"markdown": None}, {"text": 7}, {"markdown": True}, {"markdown": []}, {"text": {}},
    {"markdown": ""}, {"text": " \n\t"}, {"markdown": "a", "text": "b"},
    {"markdown": "a", "text": None}, {"markdown": None, "text": "a"},
    {"markdown": "x" * 33}, {"text": "é" * 17},
])
def test_invalid_result_fails_without_artifact(client, session, settings, source, job_type, invalid):
    settings.max_artifact_bytes = 32
    job = _job(session, source, job_type)
    response = _post(client, job, invalid)
    assert response.status_code == 422, response.text
    session.expire_all()
    assert session.get(Job, job.id).status == "failed"
    assert session.get(Job, job.id).error.startswith("resultado inválido:")
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not _path(settings, source, job_type).parent.exists()


@pytest.mark.parametrize("job_type", TYPES)
def test_utf8_byte_limit_includes_exact_boundary(client, session, settings, source, job_type):
    settings.max_artifact_bytes = 4
    job = _job(session, source, job_type)
    response = _post(client, job, {"markdown": "éé"})
    assert response.status_code == 200, response.text
    assert _path(settings, source, job_type).read_bytes() == "éé".encode("utf-8")


@pytest.mark.parametrize("payload", [None, [], "bad", {}, {"document_id": None},
    {"document_id": True}, {"document_id": False}, {"document_id": 0}, {"document_id": -1},
    {"document_id": "1"}, {"document_id": 1.0}, {"document_id": 99999}])
def test_summary_requires_positive_integer_document_id(client, session, settings, source, payload):
    job = _job(session, source, "summarize_document", payload=payload)
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 422, response.text
    session.expire_all()
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not _path(settings, source, job.type).parent.exists()


@pytest.mark.parametrize("state", ["other_course", "deleted", "stale", "null_hash", "absent"])
def test_summary_rejects_unavailable_or_stale_source(client, session, settings, source, state):
    course, document = source
    job = _job(session, source, "summarize_document")
    if state == "other_course":
        other = Course(slug="otro", name="Otro")
        session.add(other)
        session.flush()
        document.course_id = other.id
    elif state == "deleted":
        document.deleted_at = utcnow()
    elif state == "stale":
        document.content_hash = "b" * 64
    elif state == "null_hash":
        job.payload = {"document_id": document.id, "content_hash": None}
    else:
        session.delete(document)
    session.commit()
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == (409 if state == "stale" else 422), response.text
    session.expire_all()
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not (settings.courses_dir / course.slug / "output").exists()


def test_summary_accepts_payload_without_hash(client, session, source):
    job = _job(session, source, "summarize_document", payload={"document_id": source[1].id})
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("job_type", TYPES)
def test_course_is_required(client, session, settings, source, job_type):
    job = _job(session, source, job_type, course_id=None)
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 422, response.text
    session.expire_all()
    assert session.scalars(select(GeneratedArtifact)).all() == []
    assert not _path(settings, source, job_type).parent.exists()


@pytest.mark.parametrize("job_type", TYPES)
@pytest.mark.parametrize("location", ["course", "output", "file"])
def test_symlinks_outside_data_leave_job_done_and_projection_repairable(
        client, app, session, settings, source, tmp_path, job_type, location):
    target = _path(settings, source, job_type)
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "sentinel.md"
    sentinel.write_text("intacto")
    if location == "course":
        link = settings.courses_dir / source[0].slug
    elif location == "output":
        link = settings.courses_dir / source[0].slug / "output"
    else:
        link = target
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(sentinel if location == "file" else outside,
                    target_is_directory=location != "file")
    job = _job(session, source, job_type)
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 200, response.text
    session.expire_all()
    artifact = session.get(GeneratedArtifact, response.json()["outcome"]["artifact_id"])
    assert artifact.projection_dirty and artifact.projection_error
    assert session.get(Job, job.id).status == "done"
    assert sentinel.read_text() == "intacto" and list(outside.iterdir()) == [sentinel]
    link.unlink()
    assert repair_artifacts(app.state.engine, settings) == {"projected": 1, "failed": 0}
    assert target.read_text(encoding="utf-8") == MARKDOWN
    assert sentinel.read_text() == "intacto"


def test_invalid_course_slug_is_persisted_as_projection_error(client, session, settings, source):
    job = _job(session, source, "update_scratchpad")
    source[0].slug = "../escape"
    session.commit()
    response = _post(client, job, {"markdown": MARKDOWN})
    assert response.status_code == 200, response.text
    session.expire_all()
    artifact = session.scalar(select(GeneratedArtifact))
    assert artifact.projection_dirty and "slug inválido" in artifact.projection_error
    assert session.get(Job, job.id).status == "done"
    assert not (settings.data_dir / "escape").exists()


@pytest.mark.parametrize("relative_path", ["../escape.md", "/tmp/escape.md", "output/../escape.md",
                                          "output\\escape.md", "output/a:b.md", ""])
def test_repair_rejects_unsafe_persisted_paths(app, session, settings, source, relative_path, monkeypatch):
    artifact = GeneratedArtifact(course_id=source[0].id, kind="scratchpad",
        relative_path=relative_path, content=MARKDOWN, projection_dirty=True)
    session.add(artifact)
    session.commit()

    def forbidden_write(*args):
        pytest.fail("la ruta insegura no debe alcanzar _atomic_write")

    monkeypatch.setattr(artifacts, "_atomic_write", forbidden_write)
    assert repair_artifacts(app.state.engine, settings) == {"projected": 0, "failed": 1}
    session.refresh(artifact)
    assert artifact.projection_dirty and artifact.projection_error
