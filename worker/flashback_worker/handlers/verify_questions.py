"""Prepara el contexto limpio de verificación."""
import json
from ..prompts import question_verification as template


def prepare(data):
    clean = {key: data[key] for key in ("fragment", "questions", "duplicate_candidates", "round", "journal") if key in data}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
