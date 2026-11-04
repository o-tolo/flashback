"""Prepara los datos del trabajo de generación."""
import json
from ..prompts import question_generation as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo (content es FOCUS):\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
