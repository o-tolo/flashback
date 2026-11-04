"""Prepara la pregunta y el fragmento para su corrección."""
import json
from ..prompts import question_fix as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
