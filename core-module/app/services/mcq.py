## @file mcq.py
# @brief Validación compartida de preguntas MCQ y equivalencia normalizada de opciones.

"""Contrato MCQ único para altas, edición manual y selección de preguntas."""

import unicodedata

from ..config import Settings


## @brief Señala un incumplimiento del contrato único de MCQ.
# @details Hereda de ValueError para que rutas y pipelines traduzcan la invalidez sin insertar contenido
# parcial.
class MCQValidationError(ValueError):
    pass


## @brief Calcula una clave de comparación para detectar respuestas equivalentes.
# @details Aplica Unicode NFKC y casefold, elimina caracteres de formato y compacta espacios. Recorta
# puntuación periférica conservando símbolos matemáticos y nombres como C++; no modifica el texto original.
# @param value Texto de una respuesta o distractor cuya equivalencia visual se evalúa.
# @return Cadena normalizada para comparar opciones.
def normalize_option(value: str) -> str:
    # NFKC/casefold unifican variantes Unicode y mayúsculas; se ignoran caracteres de formato y espacios repetidos.
    # Esta clave de comparación evita opciones visualmente equivalentes sin reescribir el texto mostrado al usuario.
    value = unicodedata.normalize("NFKC", value).casefold()
    value = "".join(char for char in value if unicodedata.category(char) != "Cf")
    value = " ".join(value.split())
    # Ignora puntuación de frase periférica, conservando signos matemáticos y C++.
    return value.strip(" .!?¿¡") or value


## @brief Valida y limpia todo el payload MCQ antes de admitirlo en el catálogo.
# @details Comprueba statement/answer, cantidad mínima de distractores, unicidad normalizada y ausencia de la
# correcta entre ellos. La explicación es texto opcional; solo después de validar se limita la reserva a
# distractors_stored.
# @param item Objeto candidato que debe contener los campos requeridos de una MCQ.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Diccionario nuevo con statement, answer, distractors y explanation limpios.
# @exception MCQValidationError si el objeto, textos, opciones o límites no satisfacen el contrato.
def validate_mcq(item: object, settings: Settings) -> dict:
    # Se valida el conjunto completo antes de truncar a distractors_stored, garantizando suficientes opciones únicas.
    # El diccionario devuelto normaliza bordes y excluye campos ajenos al contrato público de una MCQ.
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
    # keys compara distractores entre sí y contra answer; explanation es opcional, pero siempre debe ser texto.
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


## @brief Consulta repasabilidad del payload sin editar datos antiguos ni lanzar por su invalidez.
# @details Reutiliza validate_mcq y convierte MCQValidationError en False; el diccionario limpio no se guarda
# ni sustituye al payload recibido.
# @param payload Contenido JSON de la pregunta o entidad que se procesa, sin modificar el objeto original.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return True si el payload cumple el contrato actual, False si no lo cumple.
def is_valid_mcq(payload: object, settings: Settings) -> bool:
    """Permite excluir material antiguo inválido sin modificar sus datos/historial."""
    try:
        validate_mcq(payload, settings)
    except MCQValidationError:
        return False
    return True
