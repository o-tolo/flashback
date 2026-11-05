"""Prepara los datos del trabajo verify_notes."""
import json
from ..prompts import build_verify as template


def prepare(data):
    clean = {key: data[key] for key in ("build_id", "sections", "language", "journal") if key in data}
    clean["sections"] = [
        {key: section[key] for key in ("id", "heading_path", "markdown", "units") if key in section}
        for section in clean.get("sections", [])
    ]
    return template, [{"role": "system", "content": template.SYSTEM},
                      {"role": "user", "content": "Datos del trabajo:\n" + json.dumps(clean, ensure_ascii=False, sort_keys=True)}]
