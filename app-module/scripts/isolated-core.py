"""Run the real Core against disposable data for the mobile integration suite."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID


CORE_DIR = Path(__file__).resolve().parents[2] / "core-module"
NOW = datetime(2026, 3, 29, 12, tzinfo=timezone.utc)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def stop(_signum, _frame):
    # Uvicorn restores and invokes this handler after its graceful shutdown.
    # SystemExit still unwinds TemporaryDirectory, including on a failed test.
    raise SystemExit(0)


def main():
    port = int(os.environ.get("CORE_TEST_PORT", "8100"))
    if not 1 <= port <= 65535:
        raise ValueError("CORE_TEST_PORT must be between 1 and 65535")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    with TemporaryDirectory(prefix="bitacora-app-core-") as data_dir:
        os.environ.update({
            "DATA_DIR": data_dir,
            "USER_TIMEZONE": "Europe/Madrid",
            "DAILY_QUESTION_BUDGET": "50",
            "NEW_QUESTIONS_PER_DAY": "20",
            "DAILY_REVIEW_GOAL": "20",
            "DISTRACTORS_STORED": "5",
            "DISTRACTORS_SHOWN": "3",
            "FSRS_FAST_MS": "4000",
            "FSRS_SLOW_MS": "12000",
            "EMBEDDING_DIM": "1024",
        })
        # Report ownership so the parent can remove only this directory if a
        # forced shutdown becomes necessary. No device tokens enter the log.
        print(json.dumps({"event": "isolated-core-data", "path": data_dir}), flush=True)
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=CORE_DIR, env=os.environ.copy(), check=True,
        )
        sys.path.insert(0, str(CORE_DIR))

        import uvicorn

        from app.config import Settings
        from app.main import app
        from app.models import Course, Question, QuestionState, ReviewGroup
        from app.services import mobile_sync, planning, stats

        settings = Settings()
        settings.devices_path.write_text(
            "app-test-review review\napp-test-admin admin\n", encoding="utf-8",
        )
        planning.datetime = Clock
        mobile_sync.datetime = Clock
        stats.datetime = Clock

        with app.state.session_factory() as session:
            session.add(ReviewGroup(id=2, name="Prioritario", weight=3, enabled=True))
            session.flush()
            for course_id, group_id in ((11, 1), (12, 2), (13, 2)):
                session.add(Course(
                    id=course_id, slug=f"curso-{course_id}",
                    name=f"Curso {course_id}", review_group_id=group_id,
                ))
            session.flush()
            for number in range(1, 13):
                fresh = number > 8
                row = Question(
                    id=str(UUID(int=number)),
                    course_id=13 if fresh else (11 if number % 2 else 12),
                    type="mcq", status="active",
                    payload={
                        "statement": f"Pregunta {number}: ¿capital de Francia?",
                        "answer": "París",
                        "distractors": ["Roma", "Lima", "Oslo", "Quito", "Tokio"],
                        "explanation": "París es la capital de Francia.",
                    },
                )
                row.state = QuestionState(
                    state="new" if fresh else "review", reps=0 if fresh else 1,
                    lapses=0, stability=0 if fresh else number / 3,
                    difficulty=0 if fresh else 5,
                    due=None if fresh else (NOW - timedelta(days=1)).replace(tzinfo=None),
                    last_review=None if fresh else (NOW - timedelta(days=2)).replace(tzinfo=None),
                )
                session.add(row)
            session.commit()

        print(json.dumps({"event": "isolated-core-seeded", "questions": 12}), flush=True)
        try:
            uvicorn.run(app, host="127.0.0.1", port=port, loop="asyncio",
                        log_level="warning", access_log=False)
        finally:
            app.state.engine.dispose()


if __name__ == "__main__":
    main()
