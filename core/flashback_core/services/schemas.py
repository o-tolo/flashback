"""JSON Schema de salida por tipo de trabajo (C1).

El Core entrega `output_schema` al Worker (que restringe la generación con él)
y valida siempre el resultado contra el mismo esquema, además de sus reglas.
"""

from jsonschema import Draft202012Validator

from ..config import Settings

QUESTION_KINDS = ["concept", "relation", "application", "procedure"]


def _journal_entry() -> dict:
    return {"type": "string", "minLength": 1, "maxLength": 600}


def generate_questions_schema(payload: dict, settings: Settings) -> dict:
    target = int(payload.get("target_count") or 1)
    question = {
        "type": "object", "additionalProperties": False,
        "required": ["statement", "answer", "distractors", "explanation", "kind", "difficulty"],
        "properties": {
            "statement": {"type": "string", "minLength": 1},
            "answer": {"type": "string", "minLength": 1},
            "distractors": {"type": "array", "minItems": settings.distractors_stored,
                            "maxItems": settings.distractors_stored,
                            "items": {"type": "string", "minLength": 1}},
            "explanation": {"type": "string", "minLength": 1},
            "kind": {"enum": QUESTION_KINDS},
            "difficulty": {"type": "integer", "minimum": 1, "maximum": 5},
        },
    }
    return {
        "type": "object", "additionalProperties": False,
        "required": ["questions", "skipped_reason", "journal_entry"],
        "properties": {
            "questions": {"type": "array", "maxItems": target + 1, "items": question},
            "skipped_reason": {"type": ["string", "null"]},
            "journal_entry": _journal_entry(),
        },
    }


def journal_compact_schema(payload: dict, settings: Settings) -> dict:
    return {
        "type": "object", "additionalProperties": False, "required": ["journal", "journal_entry"],
        "properties": {"journal": {"type": "string", "minLength": 1}, "journal_entry": _journal_entry()},
    }


SCHEMAS = {
    "generate_questions": generate_questions_schema,
    "journal_compact": journal_compact_schema,
}


def output_schema(job_type: str, payload: dict, settings: Settings) -> dict:
    return SCHEMAS[job_type](payload, settings)


def schema_errors(schema: dict, output: object) -> list[str]:
    validator = Draft202012Validator(schema)
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}"
            for e in sorted(validator.iter_errors(output), key=lambda e: list(map(str, e.absolute_path)))]
