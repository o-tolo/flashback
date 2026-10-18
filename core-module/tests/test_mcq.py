"""Validación C2 compartida por worker, importación y futura selección de repaso."""

from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.config import Settings
from app.models import Question
from app.services.projection import projection_path
from app.services.results import ResultValidationError, _validate_mcq
from tests.conftest import headers
from tests.test_integrity import PAYLOAD, setup_document, write_projection


INVALID_PAYLOADS = [
    None, [], "pregunta", 42,
    {**PAYLOAD, "statement": " \n "},
    {**PAYLOAD, "answer": ""},
    {**PAYLOAD, "statement": 123},
    {**PAYLOAD, "answer": False},
    {**PAYLOAD, "distractors": ["Pila", "Árbol"]},
    {**PAYLOAD, "distractors": ["Pila", "Árbol", " PILA. "]},
    {**PAYLOAD, "distractors": ["Pila", "Árbol", " COLA. "]},
    {**PAYLOAD, "distractors": ["Pila", "Árbol", "Cola\u200b"]},
    {**PAYLOAD, "answer": "café", "distractors": ["Pila", "Árbol", "cafe\u0301"]},
    {**PAYLOAD, "distractors": ["Pila", "Árbol", "\t"]},
    {**PAYLOAD, "distractors": ["Pila", "Árbol", 1]},
    {**PAYLOAD, "distractors": "Pila, árbol, montículo"},
    {**PAYLOAD, "explanation": {"text": "inválido"}},
    {**PAYLOAD, "explanation": None},
]


@pytest.mark.parametrize("payload", INVALID_PAYLOADS)
def test_invalid_mcq_is_rejected(payload, settings):
    with pytest.raises(ResultValidationError):
        _validate_mcq(payload, settings)


def test_mcq_trims_and_caps_without_mutating_input(settings):
    payload = {**PAYLOAD, "statement": "  Enunciado  ", "answer": " Cola ",
               "distractors": [" Pila ", "Árbol", "Grafo", "Conjunto", "Lista", "Matriz"]}
    original = deepcopy(payload)
    validated = _validate_mcq(payload, settings)
    assert validated["statement"] == "Enunciado"
    assert validated["answer"] == "Cola"
    assert validated["distractors"] == ["Pila", "Árbol", "Grafo", "Conjunto", "Lista"]
    assert payload == original
    assert len(validated["distractors"]) >= settings.distractors_shown


def test_option_normalization_preserves_meaningful_symbols(settings):
    for answer, distractors in [("1", ["-1", "+1", "1.5"]),
                                ("C", ["C++", "C#", "C--"])]:
        assert _validate_mcq({**PAYLOAD, "answer": answer, "distractors": distractors}, settings)


@pytest.mark.parametrize("shown, stored", [(0, 5), (3, 2), (3, 0)])
def test_invalid_option_configuration_fails_early(tmp_path, shown, stored):
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path, distractors_shown=shown, distractors_stored=stored)


@pytest.mark.parametrize("channel", ["worker", "manual"])
@pytest.mark.parametrize("change", [
    {"distractors": ["Pila", "Árbol"]},
    {"distractors": ["Pila", "Árbol", " PILA. "]},
    {"distractors": ["Pila", "Árbol", " COLA. "]},
    {"statement": "\t"}, {"answer": " "}, {"explanation": 42},
])
def test_invalid_payload_rejected_at_both_entry_points(client, session, settings, channel, change):
    document = setup_document(client, session, settings)
    payload = {**PAYLOAD, **change}
    if channel == "worker":
        client.post("/generation", json={"document_ids": [document.id]}, headers=headers("admin"))
        job = client.post("/jobs/claim", json={"worker_id": "w"}, headers=headers("worker")).json()["job"]
        response = client.post(f"/jobs/{job['id']}/result", headers=headers("worker"), json={
            "worker_id": "w", "result": {"questions": [payload]},
        })
    else:
        write_projection(projection_path(document, settings), document, [{"id": str(uuid4()), **payload}])
        response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 422, response.text
    assert list(session.scalars(select(Question))) == []


def test_manual_mcq_stores_bounded_valid_distractors(client, session, settings):
    document = setup_document(client, session, settings)
    question_id = str(uuid4())
    write_projection(projection_path(document, settings), document, [{
        "id": question_id, **PAYLOAD,
        "distractors": ["Pila", "Árbol", "Grafo", "Conjunto", "Lista", "Matriz"],
    }])
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 200, response.text
    question = session.get(Question, question_id)
    assert len(question.payload["distractors"]) == settings.distractors_stored


def test_invalid_manual_edit_does_not_update_other_document(client, session, settings):
    from tests.test_integrity import question_for, upload
    from app.models import Document
    first = setup_document(client, session, settings)
    question = question_for(session, first)
    second = session.get(Document, upload(client, filename="other.md")["id"])
    write_projection(projection_path(first, settings), first, [{
        "id": question.id, **PAYLOAD, "statement": "No se debe confirmar",
    }])
    write_projection(projection_path(second, settings), second, [{
        "id": str(uuid4()), **PAYLOAD, "distractors": ["Pila", "Pila", "Pila"],
    }])
    response = client.post("/courses/grafos/sync", headers=headers("admin"))
    assert response.status_code == 422, response.text
    session.expire_all()
    assert session.get(Question, question.id).payload == PAYLOAD


def test_validity_predicate_rejects_legacy_invalid_payload(settings):
    from app.services.mcq import is_valid_mcq
    assert is_valid_mcq(PAYLOAD, settings)
    for payload in INVALID_PAYLOADS:
        assert not is_valid_mcq(payload, settings)
