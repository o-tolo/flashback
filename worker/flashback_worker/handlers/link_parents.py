"""Prepara los datos del trabajo link_parents."""
import json
from ..prompts import node_links as template


def prepare(data):
    clean = {key: value for key, value in data.items() if key != "journal"}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
