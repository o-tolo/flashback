import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta
from uuid import uuid4

import sqlite_vec
from sqlalchemy import select

from flashback_core.cli import main, restore
from flashback_core.db import make_engine, make_session_factory
from flashback_core.models import Course, Question, QuestionState, ReviewLog
from flashback_core.scheduler.fsrs import FSRSScheduler
from flashback_core.services.backup import append_reviews, backup_db, check_db_backup, dump_questions, flush_questions
from flashback_core.services.reviews import apply_reviews


def seed(session):
    course = Course(slug="prueba", name="Prueba")
    session.add(course)
    session.flush()
    question = Question(course_id=course.id, payload={"statement": "Pregunta"})
    session.add(question)
    session.flush()
    session.add(QuestionState(question_id=question.id))
    session.commit()
    return question.id


def item(qid, at=None):
    return {"id": str(uuid4()), "question_id": qid, "correct": True, "elapsed_ms": 6000,
            "reviewed_at": at or datetime.utcnow()}


def test_question_rate_limit_and_rotation(settings, session):
    settings.backup_questions_keep = 2
    qid = seed(session)
    folder = settings.data_dir / "backups/questions"
    assert len(list(folder.glob("*.jsonl"))) == 1
    session.get(Question, qid).status = "retired"
    session.commit()
    assert len(list(folder.glob("*.jsonl"))) == 1
    flush_questions(settings)
    latest = sorted(folder.glob("*.jsonl"))[-1]
    assert json.loads(latest.read_text())["question"]["status"] == "retired"
    dump_questions(settings, force=True)
    assert len(list(folder.glob("*.jsonl"))) == 2


def test_reviews_append_idempotent_and_disk_error(settings, session, monkeypatch):
    qid = seed(session)
    review = item(qid)
    apply_reviews(session, [review], FSRSScheduler(), settings)
    row = session.get(ReviewLog, review["id"])
    append_reviews(settings, [row])
    path = settings.data_dir / "backups/reviews/reviews.jsonl"
    assert len(path.read_text().splitlines()) == 1
    monkeypatch.setattr("flashback_core.services.backup.os.fsync", lambda _: (_ for _ in ()).throw(OSError("disco")))
    second = item(qid)
    apply_reviews(session, [second], FSRSScheduler(), settings)
    assert session.get(ReviewLog, second["id"]) is not None
    assert session.get(QuestionState, qid).reps == 2


def test_copy_concurrent_reviews_and_restore(settings, app):
    with app.state.session_factory() as session:
        qid = seed(session)
        first = item(qid, datetime(2026, 1, 1))
        apply_reviews(session, [first], FSRSScheduler(), settings)
    # Aseguramos varias tandas de páginas para intercalar escrituras dentro del backup.
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("CREATE TABLE spike_padding (value BLOB)")
        conn.execute("INSERT INTO spike_padding VALUES (zeroblob(1048576))")
    copying = threading.Event()
    written = threading.Event()
    errors = []
    def writer():
        try:
            with app.state.session_factory() as session:
                assert copying.wait(5)
                for i in range(12):
                    apply_reviews(session, [item(qid, datetime(2026, 1, 2) + timedelta(minutes=i))], FSRSScheduler(), settings)
                written.set()
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=writer)
    thread.start()
    def during_copy(_status, _remaining, _total):
        if not copying.is_set():
            assert _remaining > 0
            copying.set()
            assert written.wait(15)
    copy = backup_db(settings, progress=during_copy)
    thread.join(20)
    assert not thread.is_alive() and not errors and copy
    with app.state.session_factory() as session:
        after_copy = item(qid, datetime(2026, 2, 1))
        apply_reviews(session, [after_copy], FSRSScheduler(), settings)
        original = session.get(QuestionState, qid)
        expected = (original.reps, original.stability, original.difficulty, original.due, original.last_review)
    with sqlite3.connect(copy) as conn:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        reviews = conn.execute("SELECT count(*) FROM review_logs").fetchone()[0]
        assert conn.execute("SELECT reps FROM question_states WHERE question_id=?", (qid,)).fetchone()[0] == reviews
    app.state.engine.dispose()
    restore(settings, copy, settings.data_dir / "backups/reviews/reviews.jsonl", force=True)
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            assert len(session.scalars(select(ReviewLog)).all()) == 14
            state = session.get(QuestionState, qid)
            assert (state.reps, state.stability, state.difficulty, state.due, state.last_review) == expected
    finally:
        engine.dispose()


def test_check_only_if_due(settings, app):
    path = backup_db(settings)
    assert not check_db_backup(settings)
    old = datetime.now().timestamp() - 100 * 3600
    os.utime(path, (old, old))
    assert check_db_backup(settings)
    # Esperamos a que el hilo termine antes de retirar el directorio temporal.
    from flashback_core.services.backup import _lock
    with _lock(settings, "db"):
        pass


def test_cli_doctor_devices_and_reindex(settings, capsys):
    assert main(["migrate", "--data-dir", str(settings.data_dir)]) == 0
    assert main(["devices", "add", "worker", "--name", "test", "--data-dir", str(settings.data_dir)]) == 0
    token = capsys.readouterr().out.strip()
    assert len(token) > 40
    assert main(["devices", "list", "--data-dir", str(settings.data_dir)]) == 0
    assert token not in capsys.readouterr().out
    assert main(["reindex-embeddings", "--data-dir", str(settings.data_dir)]) == 0
    assert main(["doctor", "--data-dir", str(settings.data_dir)]) == 0
