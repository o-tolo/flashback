## @file mcq.py
# @brief Validación compartida de preguntas MCQ y equivalencia normalizada de opciones.

"""Contrato MCQ único para altas, edición manual y selección de preguntas."""

import unicodedata

from ..config import Settings


## @brief Señala un incumplimiento del contrato único de MCQ.
# @details Permite rechazar una pregunta antes de insertar contenido parcial.
class MCQValidationError(ValueError):
    pass


def normalize_option(value: str) -> str:
    """Normaliza Unicode y mayúsculas para comparar opciones."""
    return unicodedata.normalize("NFKC", value).lower().strip()


## @brief Valida y limpia todo el payload MCQ antes de admitirlo en el catálogo.
# @details Valida enunciado, respuesta y distractores distintos. Comprueba explanation y devuelve solo los
# campos MCQ, con los textos recortados y la reserva limitada.
# @param item Objeto candidato que debe contener los campos requeridos de una MCQ.
# @param settings Cantidad de distractores que se muestran y se conservan.
# @return Diccionario nuevo con statement, answer, distractors y explanation limpios.
# @exception MCQValidationError si el objeto, textos, opciones o límites no satisfacen el contrato.
def validate_mcq(item: object, settings: Settings) -> dict:
    # Comprobamos los campos y los distractores antes de limitar la reserva almacenada.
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
    # Comparamos las claves normalizadas para detectar distractores repetidos o iguales a answer.
    if len(set(keys)) != len(keys):
        raise MCQValidationError("los distractores deben ser distintos entre sí")
    if normalize_option(item["answer"]) in keys:
        raise MCQValidationError("ningún distractor puede coincidir con la respuesta correcta")
    explanation = item.get("explanation", "")
    if not isinstance(explanation, str):
        raise MCQValidationError("explanation debe ser una cadena")
    payload = {
        "statement": item["statement"].strip(), "answer": item["answer"].strip(),
        "distractors": [value.strip() for value in distractors][:settings.distractors_stored],
        "explanation": explanation.strip(),
    }
    payload["payload_version"] = item.get("payload_version", 1)
    for key in ("kind", "difficulty"):  # metadatos para estadísticas; la app no los usa
        if key in item:
            payload[key] = item[key]
    return payload


## @brief Consulta repasabilidad del payload sin editar datos antiguos ni lanzar por su invalidez.
# @details Convierte MCQValidationError en False; conserva el payload recibido.
# @param payload Contenido JSON de la pregunta o entidad que se procesa, sin modificar el objeto original.
# @param settings Límites de distractores almacenados y mostrados usados para validar el payload.
# @return True si el payload cumple el contrato actual, False si no lo cumple.
def is_valid_mcq(payload: object, settings: Settings) -> bool:
    """Permite excluir material antiguo inválido sin modificar sus datos/historial."""
    try:
        validate_mcq(payload, settings)
    except MCQValidationError:
        return False
    return True
