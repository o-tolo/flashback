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


def verify_flagged_schema(payload, settings):
    item = {"type": "object", "additionalProperties": False, "required": ["id", "user_right", "c"],
            "properties": {"id": {"type": "string", "minLength": 1}, "user_right": {"type": "boolean"},
                           "c": {"enum": [*VERIFY_CATEGORIES[:-1], None]}}}
    return {"type": "object", "additionalProperties": False, "required": ["items", "journal_entry"],
            "properties": {"items": {"type": "array", "items": item}, "journal_entry": _journal_entry()}}


def fix_question_schema(payload, settings):
    return {"type": "object", "additionalProperties": False, "required": ["result", "question", "journal_entry"],
            "properties": {"result": {"enum": ["fixed", "unfixable"]},
                           "question": {"anyOf": [question_schema(settings), {"type": "null"}]},
                           "journal_entry": _journal_entry()}}


def improve_explanation_schema(payload, settings):
    return {"type": "object", "additionalProperties": False, "required": ["explanation", "journal_entry"],
            "properties": {"explanation": {"type": "string", "minLength": 1}, "journal_entry": _journal_entry()}}


def journal_compact_schema(payload, settings):
    return {"type": "object", "additionalProperties": False, "required": ["journal", "journal_entry"],
            "properties": {"journal": {"type": "string", "minLength": 1}, "journal_entry": _journal_entry()}}


def _object(properties, required=None):
    return {"type": "object", "additionalProperties": False, "required": required or list(properties),
            "properties": properties}


def _array(items):
    return {"type": "array", "items": items}


def build_schema(job_type):
    string = {"type": "string"}
    unit_id = {"type": "integer", "minimum": 1}
    strings = _array(string)
    ids = _array(unit_id)
    topic = _object({"title": {"type": "string", "minLength": 1}, "objective": string, "unit_ids": ids,
                     "prerequisites": strings, "needs_reference": {"type": "boolean"}, "reference_hints": strings})
    discarded = _object({"unit_id": unit_id, "reason": {"enum": ["duplicate_of", "non_content", "out_of_scope"]},
                         "duplicate_of": unit_id}, ["unit_id", "reason"])
    section = _object({"id": string, "v": {"enum": ["ok", "bad"]},
                       "c": _array({"enum": ["unsupported", "omission", "error", "unclear"]}),
                       "q": {**strings, "maxItems": 3}})
    classification = _object({"unit_id": unit_id, "class": {"enum": ["nuevo", "amplía", "cubierto", "contradice"]},
                              "section_path": {"type": ["string", "null"]}, "note": {"type": ["string", "null"]}},
                             ["unit_id", "class"])
    fields = {
        "build_inventory": {"units": _array(_object({"id": unit_id, "concepts": strings, "summary": string}))},
        "build_outline": {"topics": _array(topic), "discarded": _array(discarded)},
        "build_refs": {"selected": _array(_object({"unit_id": unit_id, "reason": string}))},
        "build_section": {"markdown": {"type": "string", "minLength": 1}, "defines": strings,
                          "gaps": strings, "conflicts": strings, "used_units": ids},
        "build_integrate": {"classifications": _array(classification),
                            "new_topics": _array(_object({"title": string, "objective": string, "unit_ids": ids}))},
        "build_fix": {"markdown": {"type": "string", "minLength": 1}},
        "verify_notes": {"sections": _array(section)},
    }
    return _object({**fields[job_type], "journal_entry": _journal_entry()})


SCHEMAS = {"generate_questions": generate_questions_schema, "verify_questions": verify_questions_schema,
           "verify_flagged": verify_flagged_schema,
           "fix_question": fix_question_schema, "journal_compact": journal_compact_schema,
           "improve_explanation": improve_explanation_schema}
for _kind in ("build_inventory", "build_outline", "build_refs", "build_section", "build_integrate", "build_fix", "verify_notes"):
    SCHEMAS[_kind] = lambda payload, settings, kind=_kind: build_schema(kind)


def output_schema(job_type, payload, settings):
    return SCHEMAS[job_type](payload, settings)


def schema_errors(schema, output):
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}"
            for e in sorted(Draft202012Validator(schema).iter_errors(output), key=lambda e: list(map(str, e.absolute_path)))]
