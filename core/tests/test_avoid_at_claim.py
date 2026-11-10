"""La lista de preguntas a evitar se calcula al reclamar el trabajo, no al crearlo."""
from flashback_core.models import Course, Question
from flashback_core.routers.jobs import serialize_job
from flashback_core.services import jobs as job_service
from flashback_core.services.generation import generate_more
from flashback_core.services.ingest import ingest_document

MARKDOWN = "# Raíz\n\n## Uno\n\nTexto del primer tema.\n\n## Dos\n\nTexto del segundo tema.\n"


def mcq(statement):
    return {"statement": statement, "answer": "Sí", "distractors": ["No", "Tal vez", "Nunca", "Siempre", "Quizá"],
            "explanation": "Explicación suficientemente larga para pasar las comprobaciones de calidad."}


def setup(session, settings, embedder):
    settings.chunk_min_tokens = 0
    course = Course(slug="curso", name="Curso", description="")
    session.add(course)
    session.commit()
    document, _ = ingest_document(session, course, "input/apuntes/a.md", MARKDOWN, settings, embedder)
    ids = generate_more(session, document, settings, 10)
    session.commit()
    return course, document, ids


def claim_input(session, settings):
    job_service.set_control(session, settings, "drain")
    session.commit()
    job, reason = job_service.claim(session, "worker", settings, ["generate"], ["generate_questions"])
    assert job is not None, reason
    return job, serialize_job(session, job, settings)["input"]


def test_questions_created_after_the_job_still_appear_in_avoid(session, settings, embedder):
    course, document, ids = setup(session, settings, embedder)
    chunk_id = None
    session.add_all([Question(course_id=course.id, source_document_id=document.id, payload=mcq("¿Pendiente de verificar?"), status="pending_verification"),
                     Question(course_id=course.id, source_document_id=document.id, payload=mcq("¿Ya activa?"), status="active"),
                     Question(course_id=course.id, source_document_id=document.id, payload=mcq("¿Retirada?"), status="retired")])
    session.commit()
    job, data = claim_input(session, settings)
    assert "¿Pendiente de verificar?" in data["avoid"] and "¿Ya activa?" in data["avoid"]
    assert "¿Retirada?" not in data["avoid"]
    assert job.payload["avoid"] == []  # lo guardado al crear el trabajo no cambia


def test_questions_of_the_same_chunk_come_first_and_are_not_pushed_out(session, settings, embedder):
    course, document, ids = setup(session, settings, embedder)
    settings.generation_avoid_recent = 1
    first_job = session.get(__import__("flashback_core.models", fromlist=["Job"]).Job, ids[0])
    session.add(Question(course_id=course.id, chunk_id=first_job.chunk_id, source_document_id=document.id, payload=mcq("¿De este fragmento?"), status="pending_verification"))
    session.flush()
    for index in range(3):
        session.add(Question(course_id=course.id, source_document_id=document.id, payload=mcq(f"¿Reciente {index}?"), status="active"))
        session.flush()
    session.commit()
    job, data = claim_input(session, settings)
    assert job.id == first_job.id
    assert data["avoid"][0] == "¿De este fragmento?"
    assert len(data["avoid"]) == 2  # las del fragmento + 1 reciente (generation_avoid_recent=1)


def test_worker_profiles_accumulate_when_each_thread_claims_its_own(client):
    from tests.conftest import headers
    for profile in ("generate", "verify"):
        client.post("/jobs/claim", headers=headers("worker"), json={"worker_id": "w1", "profiles": [profile], "job_types": [], "capabilities": {"json_schema": True}})
    state = client.get("/admin/queue", headers=headers("admin")).json()
    assert state["worker"]["profiles"] == ["generate", "verify"]
