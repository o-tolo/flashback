"""Prepara los datos del trabajo extract_nodes."""
import json
from ..prompts import node_extraction as template


def prepare(data):
    clean = {key: value for key, value in data.items() if key != "journal"}
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del fragmento (content es la única fuente):\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
