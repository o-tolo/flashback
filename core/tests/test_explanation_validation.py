"""Las explicaciones deben enseñar: ni tan breves que repitan la respuesta ni excesivas."""
from flashback_core.config import Settings
from flashback_core.services.validation import explanation_errors, validate_questions

STATEMENT = "¿Cuándo opera un virus asociado a un programa huésped?"
ANSWER = "Cuando se ejecuta el código infectado."
GOOD = ("Un virus no es autónomo: vive dentro de otro programa y solo se activa cuando alguien lanza ese programa, "
        "porque su código se ejecuta junto con el del anfitrión. Por eso no basta con descargarlo; un gusano, en cambio, "
        "se propaga solo por la red sin necesitar que nadie abra nada.")


def question(explanation):
    return {"statement": STATEMENT, "answer": ANSWER, "distractors": ["Siempre que haya conexión a internet.", "Al arrancar el sistema operativo.",
            "Cuando el usuario actualiza el antivirus.", "Cada vez que se abre el navegador.", "Solo durante la noche."],
            "explanation": explanation, "kind": "concept", "difficulty": 2}


def check(explanation):
    return explanation_errors(explanation, STATEMENT, ANSWER, Settings(), "q")


def test_defaults_ask_for_a_real_explanation():
    settings = Settings()
    assert settings.question_explanation_min_chars == 150 and settings.question_explanation_max_chars == 600


def test_good_explanation_passes():
    assert check(GOOD) == []


def test_too_short_is_rejected():
    assert any(e.startswith("V3") and "corta" in e for e in check("El virus necesita ejecutarse dentro de otro programa."))


def test_too_long_is_rejected():
    assert any(e.startswith("V3") and "larga" in e for e in check(GOOD + " " + GOOD + " " + GOOD))


def test_restating_the_answer_is_rejected_even_if_long_enough():
    echo = ("El virus está asociado a un programa huésped y opera cuando se ejecuta el código infectado; el virus opera "
            "cuando se ejecuta el código infectado del programa huésped al que está asociado el virus, y por eso opera así.")
    assert len(echo) >= 150
    assert any(e.startswith("V7") for e in check(echo))


def test_validate_questions_uses_the_same_rules():
    output = {"questions": [question("El virus opera cuando se ejecuta el código infectado.")], "skipped_reason": None, "journal_entry": "ok"}
    _, errors = validate_questions(output, 1, Settings())
    assert any(e.startswith("V3") for e in errors)
    output["questions"] = [question(GOOD)]
    _, errors = validate_questions(output, 1, Settings())
    assert errors == []
