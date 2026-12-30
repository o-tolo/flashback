"""Prepara los datos del trabajo adopt_stub."""
import json
from ..prompts import node_adoption as template


def prepare(data):
    clean = {key: value for key, value in data.items() if key != "journal"}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
