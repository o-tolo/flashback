"""Contrato MCQ único para altas, edición manual y selección de preguntas."""

import unicodedata

from ..config import Settings


class MCQValidationError(ValueError):
    pass


def normalize_option(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    value = " ".join(value.split())
    # Ignora puntuación de frase periférica, conservando signos matemáticos y C++.
    return value.strip(" .!?¿¡") or value


def validate_mcq(item: object, settings: Settings) -> dict:
    if not isinstance(item, dict):
        raise MCQValidationError("cada pregunta debe ser un objeto")
    if not (1 <= settings.distractors_shown <= settings.distractors_stored):
        raise MCQValidationError("DISTRACTORS_STORED debe ser >= DISTRACTORS_SHOWN >= 1")
    for key in ("statement", "answer"):
        if not isinstance(item.get(key), str) or not normalize_option(item[key]):
            raise MCQValidationError(f"{key} debe ser una cadena no vacía")
    distractors = item.get("distractors")
    if not isinstance(distractors, list) or not all(
        isinstance(value, str) and normalize_option(value) for value in distractors
    ):
        raise MCQValidationError("distractors debe ser lista de cadenas no vacías")
    if len(distractors) < settings.distractors_shown:
        raise MCQValidationError(f"se requieren al menos {settings.distractors_shown} distractores")
    keys = [normalize_option(value) for value in distractors]
    if len(set(keys)) != len(keys):
        raise MCQValidationError("los distractores deben ser distintos entre sí")
    if normalize_option(item["answer"]) in keys:
        raise MCQValidationError("ningún distractor puede coincidir con la respuesta correcta")
    explanation = item.get("explanation", "")
    if not isinstance(explanation, str):
        raise MCQValidationError("explanation debe ser una cadena")
    return {
        "statement": item["statement"].strip(), "answer": item["answer"].strip(),
        "distractors": [value.strip() for value in distractors][:settings.distractors_stored],
        "explanation": explanation.strip(),
    }


def is_valid_mcq(payload: object, settings: Settings) -> bool:
    """Permite excluir material antiguo inválido sin modificar sus datos/historial."""
    try:
        validate_mcq(payload, settings)
    except MCQValidationError:
        return False
    return True
