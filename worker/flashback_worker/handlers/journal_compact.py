"""Prepara los datos del trabajo de compactación."""
import json
from ..prompts import journal_compaction as template


def prepare(data):
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
