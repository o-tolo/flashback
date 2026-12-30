"""`graph reset-questions`: borra las preguntas anteriores al grafo, de todas las asignaturas o de una sola."""
from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text

from flashback_core.cli import main
from flashback_core.models import Course, Question, QuestionFlag, QuestionState, ReviewLog
from flashback_core.services.nodes import reset_questions

PAYLOAD = {"statement": "¿Cuál es la respuesta?", "answer": "París", "distractors": ["Roma", "Lima", "Oslo", "Quito", "Tokio"],
           "explanation": "París es la respuesta correcta."}


@pytest.fixture
def two_courses(session):
    courses = []
    for number in (11, 12):
        course = Course(id=number, slug=f"curso-{number}", name=f"Curso {number}", review_group_id=1)
        session.add(course)
        question = Question(id=str(UUID(int=number)), course_id=number, payload=dict(PAYLOAD), status="active", type="mcq")
        question.state = QuestionState(state="review", reps=1, stability=1, difficulty=5, due=datetime(2026, 1, 1))
        session.add(question)
        session.flush()
        session.add(ReviewLog(id=str(UUID(int=100 + number)), question_id=question.id, rating="good", correct=True, elapsed_ms=1,
                              reviewed_at=datetime(2026, 1, 1), scheduler_version="v"))
        session.add(QuestionFlag(id=str(UUID(int=200 + number)), question_id=question.id, flagged_at=datetime(2026, 1, 1)))
        session.execute(text("INSERT INTO vec_questions (question_id, embedding) VALUES (:id, :vec)"),
                        {"id": question.id, "vec": str([1.0] + [0.0] * 767)})
        courses.append(course)
    session.commit()
    return courses


def counts(session):
    return {t: session.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            for t in ("questions", "question_states", "review_logs", "question_flags", "vec_questions")}


def test_reset_without_course_deletes_everything(session, two_courses):
    assert reset_questions(session) == 2
    session.commit()
    assert set(counts(session).values()) == {0}


def test_reset_with_course_keeps_the_other_courses(session, two_courses):
    assert reset_questions(session, two_courses[0].id) == 1
    session.commit()
    assert counts(session) == {"questions": 1, "question_states": 1, "review_logs": 1, "question_flags": 1, "vec_questions": 1}
    assert session.scalars(select(Question.course_id)).all() == [12]
    assert session.scalars(select(ReviewLog.question_id)).all() == [str(UUID(int=12))]


def test_cli_requires_yes_and_a_known_course(settings, session, two_courses, capsys):
    base = ["graph", "reset-questions", "--data-dir", str(settings.data_dir)]
    assert main(base) != 0 and counts(session)["questions"] == 2
    assert main([*base, "--yes", "--course", "no-existe"]) != 0 and counts(session)["questions"] == 2
    assert main([*base, "--yes", "--course", "curso-11"]) == 0
    assert "1 preguntas borradas de curso-11" in capsys.readouterr().out
    session.expire_all()
    assert counts(session)["questions"] == 1
