"""Comprueba las restricciones persistentes y los contratos iniciales del constructor."""

from io import BytesIO

import pytest
from sqlalchemy.exc import IntegrityError

from flashback_core.config import Settings
from flashback_core.models import Course, Document, Job, NoteBuild, NoteBuildSource
from flashback_core.services.builds import outline_coverage, propose_mode
from flashback_core.services.results import validate_output
from flashback_core.services.sources import add_source
from tests.conftest import make_course


def test_build_step_unique_and_other_jobs_unrestricted(client, session):
    make_course(client)
    course = session.query(Course).filter_by(slug="grafos").one()
    build = NoteBuild(course_id=course.id, mode="synthesis", options={})
    session.add(build)
    session.flush()
    session.add_all([
        Job(type="build_inventory", profile="build", course_id=course.id, build_id=build.id,
            step="inventory", step_key="0", payload={}),
        Job(type="generate_questions", course_id=course.id, payload={}),
        Job(type="generate_questions", course_id=course.id, payload={}),
    ])
    session.flush()
    session.add(Job(type="build_inventory", profile="build", course_id=course.id, build_id=build.id,
                    step="inventory", step_key="0", payload={}))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_build_output_validation_checks_identities(settings):
    job = Job(type="build_outline", payload={"units": [{"id": 1}, {"id": 2}]})
    topic = {"title": "Tema", "objective": "Objetivo", "unit_ids": [1], "prerequisites": [],
             "needs_reference": False, "reference_hints": []}
    output = {"topics": [topic], "discarded": [], "journal_entry": "Planificado"}
    assert validate_output(job, output, settings) == []
    topic["unit_ids"].append(999)
    assert any("desconocidas" in error for error in validate_output(job, output, settings))
    topic["unit_ids"] = [1]
    output["discarded"] = [{"unit_id": 2, "reason": "duplicate_of"}]
    assert any("duplicate_of" in error for error in validate_output(job, output, settings))


def test_verify_notes_quotes_and_build_limits(settings):
    job = Job(type="verify_notes", payload={"section_id": "tema"})
    output = {"sections": [{"id": "tema", "v": "bad", "c": ["error"], "q": ["una cita"]}],
              "journal_entry": "Revisado"}
    assert validate_output(job, output, settings) == []
    output["sections"][0]["q"] = [" ".join(["palabra"] * 13)]
    assert any("12 palabras" in error for error in validate_output(job, output, settings))
    with pytest.raises(ValueError):
        Settings(build_window_tokens=0)


def test_validacion_identidades_con_entradas_del_constructor(settings):
    topic = {"title": "Tema", "objective": "Objetivo", "unit_ids": [1], "prerequisites": [],
             "needs_reference": False, "reference_hints": []}
    outline = Job(type="build_outline", payload={"inventories": [{"unit_id": 1}]})
    output = {"topics": [topic], "discarded": [], "journal_entry": "Planificado"}
    assert validate_output(outline, output, settings) == []
    topic["unit_ids"] = [2]
    assert any("desconocidas" in e for e in validate_output(outline, output, settings))

    refs = Job(type="build_refs", payload={"candidates": [{"unit_id": 3}]})
    selection = {"selected": [{"unit_id": 3, "reason": "Amplía"}], "journal_entry": "Elegida"}
    assert validate_output(refs, selection, settings) == []
    selection["selected"][0]["unit_id"] = 4
    assert validate_output(refs, selection, settings)

    integrate = Job(type="build_integrate", payload={"new_units": [{"id": 5}]})
    classification = {"classifications": [{"unit_id": 5, "class": "cubierto"}],
                      "new_topics": [], "journal_entry": "Clasificada"}
    assert validate_output(integrate, classification, settings) == []
    classification["classifications"][0]["unit_id"] = 6
    assert validate_output(integrate, classification, settings)

    verify = Job(type="verify_notes", payload={"sections": [{"id": "s0"}]})
    verdict = {"sections": [{"id": "s0", "v": "ok", "c": [], "q": []}], "journal_entry": "Revisada"}
    assert validate_output(verify, verdict, settings) == []
    verdict["sections"][0]["id"] = "s1"
    assert validate_output(verify, verdict, settings)


def test_ingesta_y_encolado_permiten_rollback_conjunto(session, settings, embedder):
    from flashback_core.services.ingest import enqueue_generation, ingest_document

    course = Course(slug="transaccion-build", name="Transacción")
    session.add(course)
    session.commit()
    document, _ = ingest_document(session, course, "input/apuntes/build.md",
                                  "---\ntitle: Tema\nlanguage: es\n---\n\n# Tema\n\nContenido de prueba.\n",
                                  settings, embedder, commit=False)
    assert enqueue_generation(session, [document.id], settings, commit=False) > 0
    document_id = document.id
    session.rollback()
    assert session.get(Document, document_id) is None
    assert session.query(Job).filter_by(course_id=course.id).count() == 0


def test_cancelacion_y_reintento_de_paso(session, settings, embedder):
    from flashback_core.services.builds import cancel_build, retry_step
    from flashback_core.services.jobs import fail, release
    from flashback_core.services.results import process_result

    course = Course(slug="build-queue", name="Cola")
    session.add(course)
    session.flush()
    build = NoteBuild(course_id=course.id, mode="synthesis", status="inventory", options={})
    session.add(build)
    session.flush()
    pending = Job(course_id=course.id, build_id=build.id, type="build_inventory", profile="build",
                  step="inventory", step_key="w0", payload={}, status="pending")
    claimed = Job(course_id=course.id, build_id=build.id, type="build_inventory", profile="build",
                  step="inventory", step_key="w1", payload={}, status="claimed", claimed_by="w", attempts=1)
    session.add_all([pending, claimed])
    session.flush()
    cancel_build(session, build)
    session.commit()
    assert (pending.status, pending.error, claimed.cancel_requested) == ("failed", "cancelado", True)
    assert release(session, claimed.id, "w", settings).status == "failed"
    assert process_result(session, claimed, {}, settings, embedder, None) == {"cancelled": True}

    build2 = NoteBuild(course_id=course.id, mode="synthesis", status="inventory", options={})
    session.add(build2)
    session.flush()
    failed = Job(course_id=course.id, build_id=build2.id, type="build_inventory", profile="build",
                 step="inventory", step_key="w0", payload={}, status="claimed", claimed_by="w",
                 attempts=settings.job_max_attempts)
    session.add(failed)
    session.commit()
    fail(session, failed.id, "w", settings, error_kind="backend", message="Error")
    assert build2.status == "failed" and "inventory" in build2.error
    assert retry_step(session, build2).id == failed.id
    assert (build2.status, failed.status, failed.attempts) == ("inventory", "pending", 0)


def test_caducidad_de_trabajos_del_build(session, settings):
    from datetime import timedelta
    from sqlalchemy import text
    from flashback_core.models import utcnow
    from flashback_core.services.jobs import requeue_expired

    course = Course(slug="build-expired", name="Caducidad")
    session.add(course)
    session.flush()
    cancelled = NoteBuild(course_id=course.id, mode="synthesis", status="cancelled", options={})
    active = NoteBuild(course_id=course.id, mode="synthesis", status="inventory", options={})
    session.add_all([cancelled, active])
    session.flush()
    jobs = [Job(course_id=course.id, build_id=build.id, type="build_inventory", profile="build",
                step="inventory", step_key="w0", payload={}, status="claimed", claimed_by="w",
                attempts=attempts, lease_expires_at=utcnow() - timedelta(seconds=1))
            for build, attempts in ((cancelled, 1), (active, settings.job_max_attempts))]
    session.add_all(jobs)
    session.commit()
    requeue_expired(session, settings)
    assert session.execute(text("SELECT status FROM jobs WHERE id=:id"), {"id": jobs[0].id}).scalar_one() == "failed"
    assert (jobs[0].status, jobs[0].error) == ("failed", "cancelado")
    assert jobs[1].status == "failed" and active.status == "failed" and "inventory" in active.error


def test_propose_mode_and_outline_coverage(session, settings, embedder):
    course = Course(slug="curso", name="Curso")
    session.add(course)
    session.commit()
    source, _ = add_source(session, course, "origen.md", BytesIO(
        b"---\ntitle: Materia\nlanguage: es\n---\n\n# Materia\n\nContenido de la fuente.\n"),
        "base", settings, embedder)
    assert propose_mode(session, course, [source], settings) == "identity"
    reference, _ = add_source(session, course, "libro.txt", BytesIO(b"Texto de consulta."),
                              "reference", settings, embedder)
    assert propose_mode(session, course, [source, reference], settings) == "synthesis"
    document = Document(course_id=course.id, relative_path="input/apuntes/uno.md", content_hash="0" * 64,
                        build_id=1)
    session.add(document)
    session.flush()
    build = NoteBuild(course_id=course.id, mode="identity", status="ready", options={}, document_id=document.id)
    session.add(build)
    session.flush()
    session.add(NoteBuildSource(build_id=build.id, source_id=source.id, ordinal=0))
    session.flush()
    assert propose_mode(session, course, [reference], settings) == "integrate"
    assert outline_coverage({"topics": [{"unit_ids": [1]}], "discarded": [{"unit_id": 3}]}, [1, 2, 3]) == [2]
