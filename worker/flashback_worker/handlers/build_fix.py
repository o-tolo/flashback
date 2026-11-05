"""Prepara los datos del trabajo build_fix."""
import json
from ..prompts import build_fix as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
