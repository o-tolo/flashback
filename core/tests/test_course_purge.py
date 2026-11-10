"""Eliminar una asignatura con todo su contenido (documentos, preguntas, historial y archivos)."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from flashback_core.models import (Course, CourseJournalEntry, Document, GenerationRun, Job, Question, ReviewLog,
                                   SyncChange, Verification)
from flashback_core.services import backup
from flashback_core.services.course_purge import purge_course
from flashback_core.services.paths import course_path
from tests.conftest import NOTES_MD, headers, make_course
from tests.test_daily_plan import NOW, course, group, log, question
from tests.test_ingest import _upload


def count(session, model, *where):
    return session.scalar(select(func.count()).select_from(model).where(*where))


def build_course(session, settings, number, slug_questions=3):
    owner = course(session, number, 1)
    questions = [question(session, owner, number * 100 + n) for n in range(slug_questions)]
    for n, row in enumerate(questions):
        log(session, row, number * 100 + n, NOW - timedelta(hours=1))
    job = Job(type="generate_questions", course_id=owner.id, profile="generate", priority=5, payload={}, status="pending", attempts=0)
    session.add(job)
    session.flush()
    session.add_all([GenerationRun(job_id=job.id, kind="generate_questions", outcome="ok"),
                     Verification(target_kind="question", target_id=questions[0].id, verdict="ok"),
                     CourseJournalEntry(course_id=owner.id, job_id=job.id, entry="Hecho.")])
    session.commit()
    folder = course_path(settings, owner.slug)
    (folder / "sources").mkdir(parents=True, exist_ok=True)
    (folder / "sources" / "original.md").write_text("# apunte\n")
    return owner, questions


def test_purge_removes_everything_of_the_course_and_nothing_else(session, settings):
    victim, victim_questions = build_course(session, settings, 11)
    keeper, keeper_questions = build_course(session, settings, 12)
    victim_id, keeper_id = victim.id, keeper.id
    victim_ids, keeper_ids = [q.id for q in victim_questions], [q.id for q in keeper_questions]
    summary = purge_course(session, settings, victim.slug)
    assert summary["questions"] == 3 and summary["reviews"] == 3
    assert session.get(Course, victim_id) is None
    for model in (Question, Job):
        assert count(session, model, model.course_id == victim_id) == 0
    assert count(session, ReviewLog, ReviewLog.question_id.in_(victim_ids)) == 0
    assert count(session, Verification, Verification.target_id == victim_ids[0]) == 0
    assert count(session, GenerationRun) == 1  # solo la de la otra asignatura
    assert count(session, CourseJournalEntry, CourseJournalEntry.course_id == victim_id) == 0
    # la otra asignatura queda intacta
    assert session.get(Course, keeper_id) is not None
    assert count(session, Question, Question.course_id == keeper_id) == 3
    assert count(session, ReviewLog, ReviewLog.question_id.in_(keeper_ids)) == 3
    assert count(session, Verification, Verification.target_id == keeper_ids[0]) == 1


def test_purge_tells_the_phone_to_forget_the_course(session, settings):
    victim, victim_questions = build_course(session, settings, 11)
    victim_id, victim_slug, victim_question_ids = victim.id, victim.slug, [q.id for q in victim_questions]
    purge_course(session, settings, victim_slug)
    deleted = {(c.entity, c.entity_id) for c in session.scalars(select(SyncChange).where(SyncChange.operation == "delete"))}
    assert ("course", str(victim_id)) in deleted
    assert {("question", q) for q in victim_question_ids} <= deleted


def test_purge_archives_files_takes_a_backup_and_cleans_the_reviews_journal(session, settings):
    victim, victim_questions = build_course(session, settings, 11)
    keeper, keeper_questions = build_course(session, settings, 12)
    victim_slug, victim_question_ids, keeper_question_ids = victim.slug, [q.id for q in victim_questions], [q.id for q in keeper_questions]
    backup.append_reviews(settings, list(session.scalars(select(ReviewLog))))
    journal = settings.data_dir / "backups" / "reviews" / "reviews.jsonl"
    assert len(journal.read_text().splitlines()) == 6
    before_backups = len(list((settings.data_dir / "backups" / "db").glob("*.sqlite")))
    summary = purge_course(session, settings, victim_slug)
    assert not course_path(settings, victim_slug).exists()
    archived = settings.data_dir / summary["archived"]
    assert (archived / "sources" / "original.md").read_text() == "# apunte\n"
    assert len(list((settings.data_dir / "backups" / "db").glob("*.sqlite"))) == before_backups + 1
    kept = [json.loads(line)["question_id"] for line in journal.read_text().splitlines()]
    assert sorted(kept) == sorted(keeper_question_ids)
    removed = [json.loads(line)["question_id"] for line in (archived / "reviews-removed.jsonl").read_text().splitlines()]
    assert sorted(removed) == sorted(victim_question_ids)


def test_purge_unknown_course_is_404(session, settings):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        purge_course(session, settings, "no-existe")
    assert exc.value.status_code == 404


def login(client):
    from tests.test_ui_smoke import csrf
    page = client.get("/ui/login")
    client.post("/ui/login", data={"csrf": csrf(page), "token": "tok-admin"}, follow_redirects=False)


def test_ui_requires_typing_the_slug_and_then_deletes(client, session):
    from tests.test_ui_smoke import csrf
    course_data = make_course(client)
    _upload(client, "grafos", NOTES_MD)
    login(client)
    token = csrf(client.get("/ui/courses/grafos"))
    assert "Eliminar la asignatura y todo su contenido" in client.get("/ui/courses/grafos").text
    wrong = client.post("/ui/courses/grafos/purge", data={"csrf": token, "confirm": "otra"}, follow_redirects=False)
    assert wrong.status_code == 400 and session.get(Course, course_data["id"]) is not None
    done = client.post("/ui/courses/grafos/purge", data={"csrf": token, "confirm": "grafos"}, follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"].startswith("/ui/courses")
    session.expire_all()
    assert session.get(Course, course_data["id"]) is None and count(session, Document) == 0
