"""Comprobación local de esquema y entrada del diario."""
import json

from jsonschema import Draft202012Validator


def validate(text, schema):
    try:
        output = json.loads(text)
    except (ValueError, TypeError) as exc:
        return None, [f"JSON inválido: {exc}"]
    errors = [f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}"
              for e in sorted(Draft202012Validator(schema).iter_errors(output), key=lambda e: list(map(str, e.absolute_path)))]
    entry = output.get("journal_entry") if isinstance(output, dict) else None
    if not isinstance(entry, str) or not entry.strip() or len(entry.strip().splitlines()) > 3:
        errors.append("journal_entry debe contener de 1 a 3 líneas no vacías")
    return output, errors
