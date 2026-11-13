"""Prepara los datos del trabajo node_question."""
import json
from ..prompts import node_question as template


def prepare(data):
    clean = {key: value for key, value in data.items() if key != "journal"}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del nodo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
