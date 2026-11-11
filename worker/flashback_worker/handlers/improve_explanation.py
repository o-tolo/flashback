"""Prepara los datos del trabajo de mejora de una explicación."""
import json
from ..prompts import explanation_improvement as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
