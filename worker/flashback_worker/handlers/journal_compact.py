"""Prepara los datos del trabajo de compactación."""
import json
from ..prompts import journal_compaction as template

# El Core vuelve a compactar al superar max_tokens; si el resultado ocupa casi todo el límite, bastan unas
# pocas entradas nuevas para repetir el trabajo. Se pide la mitad para dejar margen.
TARGET_FRACTION = 0.5
CHARS_PER_TOKEN = 4


def prepare(data):
    data = dict(data)
    target = max(50, int(int(data.get("max_tokens") or 2000) * TARGET_FRACTION))
    data["objetivo_tokens"], data["objetivo_caracteres"] = target, target * CHARS_PER_TOKEN
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(data, ensure_ascii=False, sort_keys=True)}]
