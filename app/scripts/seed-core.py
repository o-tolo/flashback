#!/usr/bin/env python3
"""Create an isolated Core catalogue for the Android reconciliation test."""
import argparse
import json
import os

from flashback_core.config import Settings
from flashback_core.db import init_db, make_engine, make_session_factory
from flashback_core.models import Course
from flashback_core.services.mcq import validate_mcq
from flashback_core.services.questions import create_reviewable_question


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=int, default=8)
    args = parser.parse_args()
    if args.questions < 1:
        parser.error("--questions must be positive")
    if not os.environ.get("DATA_DIR"):
        parser.error("DATA_DIR is required")
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.devices_path.write_text("tok-review review\ntok-admin admin\n", encoding="utf-8")
    engine = make_engine(settings)
    try:
        init_db(engine, settings)
        with make_session_factory(engine)() as session:
            course = Course(slug="acceptance-a2", name="Aceptación A2")
            session.add(course)
            session.flush()
            questions = []
            for i in range(args.questions):
                payload = validate_mcq({
                    "statement": f"Pregunta de aceptación {i + 1}",
                    "answer": "Respuesta correcta",
                    "distractors": [f"Distractor {j}" for j in range(1, 6)],
                    "explanation": "Explicación de la respuesta.",
                    "payload_version": 1,
                }, settings)
                question = create_reviewable_question(session, course_id=course.id,
                    type="mcq", status="active", origin="imported", payload=payload, payload_version=1)
                questions.append(question.id)
            session.commit()
            print(json.dumps({"course_id": course.id, "question_ids": questions}))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
