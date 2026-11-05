"""Prepara los datos del trabajo build_refs."""
import json
from ..prompts import build_refs as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
