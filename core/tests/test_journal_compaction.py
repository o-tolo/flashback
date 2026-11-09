"""El diario se compacta cuando termina la actividad de la asignatura, no cada pocas entradas."""
from sqlalchemy import select

from tests.conftest import headers, make_course
from flashback_core.models import Job
from flashback_core.services.journal import add_entry


def job(session, course_id, type_="generate_questions", status="pending"):
    item = Job(type=type_, course_id=course_id, profile="generate", priority=5, payload={}, status=status, attempts=0)
    session.add(item)
    session.flush()
    return item


def compactions(session, course_id):
    return list(session.scalars(select(Job).where(Job.type == "journal_compact", Job.course_id == course_id)))


def test_no_compaction_while_the_course_still_has_work(client, session, settings):
    course = make_course(client)["id"]
    finishing, _other = job(session, course, status="claimed"), job(session, course)
    add_entry(session, course, finishing.id, "Generada.", settings)
    assert compactions(session, course) == []


def test_compaction_when_the_last_job_of_the_course_finishes(client, session, settings):
    course = make_course(client)["id"]
    finishing = job(session, course, status="claimed")
    add_entry(session, course, finishing.id, "Generada.", settings)  # entrada diminuta, muy por debajo del límite
    created = compactions(session, course)
    assert len(created) == 1 and created[0].payload["entries"][0]["entry"] == "Generada."


def test_work_in_other_courses_does_not_delay_compaction(client, session, settings):
    course = make_course(client)["id"]
    other = client.post("/courses", json={"slug": "otra", "name": "Otra", "tags": []},
                        headers=headers("admin")).json()["id"]
    job(session, other)
    finishing = job(session, course, status="claimed")
    add_entry(session, course, finishing.id, "Generada.", settings)
    assert len(compactions(session, course)) == 1


def test_finishing_a_compaction_does_not_start_another(client, session, settings):
    course = make_course(client)["id"]
    finishing = job(session, course, "journal_compact", status="claimed")
    add_entry(session, course, finishing.id, "Diario compactado.", settings)
    assert len(compactions(session, course)) == 1  # solo el propio


def test_only_one_compaction_waits_at_a_time(client, session, settings):
    course = make_course(client)["id"]
    first = job(session, course, status="claimed")
    add_entry(session, course, first.id, "Uno.", settings)
    first.status = "done"
    second = job(session, course, status="claimed")
    add_entry(session, course, second.id, "Dos.", settings)  # la compactación anterior sigue en espera
    assert len(compactions(session, course)) == 1


def test_very_large_journal_is_compacted_even_if_still_busy(client, session, settings):
    settings.journal_force_tokens = 100
    course = make_course(client)["id"]
    finishing, _other = job(session, course, status="claimed"), job(session, course)
    add_entry(session, course, finishing.id, "x" * 800, settings)  # ~200 tokens > 100
    assert len(compactions(session, course)) == 1
