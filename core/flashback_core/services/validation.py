"""Reglas deterministas para preguntas generadas y corregidas."""

import unicodedata

from .mcq import MCQValidationError, validate_mcq


def _key(value):
    return unicodedata.normalize("NFKC", value).lower().strip()


def _balanced(text):
    delimiter = None
    index = 0
    while index < len(text):
        if text[index] != "$":
            index += 1
            continue
        backslashes = 0
        position = index - 1
        while position >= 0 and text[position] == "\\":
            backslashes += 1
            position -= 1
        if backslashes % 2:
            index += 1
            continue
        token = "$$" if text[index:index + 2] == "$$" else "$"
        if delimiter is None:
            delimiter = token
        elif delimiter == token:
            delimiter = None
        else:
            return False
        index += len(token)
    return delimiter is None


def validate_questions(output, target_count, settings):
    errors = []
    questions = output["questions"]
    if (not questions and not (output.get("skipped_reason") or "").strip()) or len(questions) > target_count + 1:
        errors.append("V6: número de preguntas inválido o falta skipped_reason")
    if not output["journal_entry"].strip():
        errors.append("V1: journal_entry no puede estar vacío")
    payloads = []
    for i, item in enumerate(questions):
        prefix = f"questions/{i}"
        for field in ("statement", "answer", "explanation"):
            if not item[field].strip():
                errors.append(f"V1: {prefix}/{field} no puede estar vacío")
        distractors = item["distractors"]
        keys = [_key(d) for d in distractors]
        answer = _key(item["answer"])
        if (len(distractors) != 5 or len(distractors) < settings.distractors_shown
                or any(not k for k in keys) or len(set(keys)) != len(keys)
                or any(k in answer for k in keys if k)):
            errors.append(f"V2: {prefix}/distractors inválidos")
        if len(item["explanation"].strip()) < settings.question_explanation_min_chars:
            errors.append(f"V3: {prefix}/explanation demasiado corta")
        for text in [item["statement"], item["answer"], *distractors, item["explanation"]]:
            if not _balanced(text):
                errors.append(f"V4: {prefix} contiene delimitadores LaTeX sin balancear")
                break
        if any(_key(phrase) in _key(text) for phrase in settings.question_banned_phrases if phrase.strip()
               for text in (item["statement"], item["explanation"])):
            errors.append(f"V5: {prefix} contiene una frase prohibida")
        try:
            payload = validate_mcq(item, settings)
            mean = sum(len(d.strip()) for d in distractors) / len(distractors) if distractors else 0
            payload["length_bias"] = bool(mean and not 0.5 <= len(item["answer"].strip()) / mean <= 2.0)
            payloads.append(payload)
        except MCQValidationError as exc:
            errors.append(f"V1/V2: {prefix}: {exc}")
    return payloads, errors
