"""Reglas deterministas para preguntas generadas y corregidas."""

import re
import unicodedata

from .mcq import MCQValidationError, validate_mcq

# Palabras de relleno que no cuentan como contenido nuevo al comprobar si una explicación solo repite la respuesta.
_FILLER = frozenset("""para como pero porque este esta estos estas cuando donde entre sobre desde hasta tambien tiene tienen
puede pueden debe deben cada otro otra otros otras esto aunque mientras ademas segun solo siempre cual cuales que
sino mas muy asi""".split())


def _key(value):
    return unicodedata.normalize("NFKC", value).lower().strip()


def _words(text):
    """Palabras significativas (4+ letras, sin tildes ni mayúsculas, sin relleno) de un texto."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {word for word in re.findall(r"[a-z0-9]{4,}", plain) if word not in _FILLER}


def explanation_errors(explanation, statement, answer, settings, prefix):
    """V3 (longitud) y V7 (la explicación debe aportar algo más que el enunciado y la respuesta)."""
    errors = []
    size = len(explanation.strip())
    if size < settings.question_explanation_min_chars:
        errors.append(f"V3: {prefix}/explanation demasiado corta ({size} caracteres; mínimo "
                      f"{settings.question_explanation_min_chars}): explica por qué, no repitas la respuesta")
    elif size > settings.question_explanation_max_chars:
        errors.append(f"V3: {prefix}/explanation demasiado larga ({size} caracteres; máximo {settings.question_explanation_max_chars})")
    new = _words(explanation) - _words(statement) - _words(answer)
    if len(new) < settings.question_explanation_min_new_words:
        errors.append(f"V7: {prefix}/explanation repite el enunciado y la respuesta; explica la causa, contrasta con la opción "
                      "más tentadora o añade un ejemplo")
    return errors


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
        errors.extend(explanation_errors(item["explanation"], item["statement"], item["answer"], settings, prefix))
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
