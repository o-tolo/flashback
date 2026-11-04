"""Esquemas JSON de salida de los trabajos del Worker."""

from jsonschema import Draft202012Validator

from ..models import VERIFY_CATEGORIES

QUESTION_KINDS = ["concept", "relation", "application", "procedure"]


def _journal_entry():
    return {"type": "string", "minLength": 1, "maxLength": 600}


def question_schema(settings):
    return {"type": "object", "additionalProperties": False,
            "required": ["statement", "answer", "distractors", "explanation", "kind", "difficulty"],
            "properties": {"statement": {"type": "string", "minLength": 1},
                           "answer": {"type": "string", "minLength": 1},
                           "distractors": {"type": "array", "minItems": 5, "maxItems": 5,
                                           "items": {"type": "string", "minLength": 1}},
                           "explanation": {"type": "string", "minLength": 1},
                           "kind": {"enum": QUESTION_KINDS},
                           "difficulty": {"type": "integer", "minimum": 1, "maximum": 5}}}


def generate_questions_schema(payload, settings):
    return {"type": "object", "additionalProperties": False,
            "required": ["questions", "skipped_reason", "journal_entry"],
            "properties": {"questions": {"type": "array", "maxItems": int(payload.get("target_count") or 1) + 1,
                                         "items": question_schema(settings)},
                           "skipped_reason": {"type": ["string", "null"]}, "journal_entry": _journal_entry()}}


def verify_questions_schema(payload, settings):
    item = {"type": "object", "additionalProperties": False, "required": ["id", "v", "c", "dup_of"],
            "properties": {"id": {"type": "string", "minLength": 1}, "v": {"enum": ["ok", "bad"]},
                           "c": {"enum": [*VERIFY_CATEGORIES, None]}, "dup_of": {"type": ["string", "null"]}}}
    return {"type": "object", "additionalProperties": False, "required": ["items", "journal_entry"],
            "properties": {"items": {"type": "array", "items": item}, "journal_entry": _journal_entry()}}


def fix_question_schema(payload, settings):
    return {"type": "object", "additionalProperties": False, "required": ["result", "question", "journal_entry"],
            "properties": {"result": {"enum": ["fixed", "unfixable"]},
                           "question": {"anyOf": [question_schema(settings), {"type": "null"}]},
                           "journal_entry": _journal_entry()}}


def journal_compact_schema(payload, settings):
    return {"type": "object", "additionalProperties": False, "required": ["journal", "journal_entry"],
            "properties": {"journal": {"type": "string", "minLength": 1}, "journal_entry": _journal_entry()}}


SCHEMAS = {"generate_questions": generate_questions_schema, "verify_questions": verify_questions_schema,
           "fix_question": fix_question_schema, "journal_compact": journal_compact_schema}


def output_schema(job_type, payload, settings):
    return SCHEMAS[job_type](payload, settings)


def schema_errors(schema, output):
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}"
            for e in sorted(Draft202012Validator(schema).iter_errors(output), key=lambda e: list(map(str, e.absolute_path)))]
