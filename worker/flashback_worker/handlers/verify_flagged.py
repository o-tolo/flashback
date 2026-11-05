"""Prepara las preguntas marcadas sin contexto de generación."""
import json
from collections import Counter

from ..prompts import flagged_verification as template


def prepare(data):
    questions = []
    for question in data["questions"]:
        clean = {key: question[key] for key in ("id", "statement", "answer", "distractors", "explanation")}
        clean["fragment"] = {key: question["fragment"][key] for key in ("chunk_id", "heading_path", "content", "language")}
        questions.append(clean)
    clean = {"questions": questions, "flag_ids": data["flag_ids"], "journal": data.get("journal", "")}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]


def validate_output(data, output):
    expected = Counter(q["id"] for q in data["questions"])
    actual = Counter(item["id"] for item in output["items"])
    errors = []
    if any(count != 1 for count in expected.values()) or actual != expected:
        errors.append("items debe contener cada id de pregunta exactamente una vez")
    if any((item["user_right"] and item["c"] is None) or
           (not item["user_right"] and item["c"] is not None) for item in output["items"]):
        errors.append("c debe ser no nula si y solo si user_right es true")
    return errors
