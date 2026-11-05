import json

import pytest

from flashback_worker.__main__ import HANDLERS
from flashback_worker.backends.base import ChatResult
from test_worker import FakeBackend, FakeCore, make_worker


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items", "journal_entry"],
          "properties": {"items": {"type": "array", "items": {"type": "object", "additionalProperties": False,
              "required": ["id", "user_right", "c"], "properties": {"id": {"type": "integer"},
              "user_right": {"type": "boolean"}, "c": {"enum": [None, "wrong_answer", "ambiguous", "ungrounded", "bad_distractor", "bad_explanation"]}}}},
              "journal_entry": {"type": "string"}}}
DATA = {"questions": [{"id": 1, "statement": "Pregunta", "answer": "Respuesta", "distractors": ["Otra"],
                       "explanation": "Explicación", "fragment": {"chunk_id": 3, "heading_path": ["Tema"],
                       "content": "Fuente", "language": "es", "reasoning": "secreto"}, "reasoning": "secreto"}],
        "flag_ids": [42], "journal": "Diario", "reason": "secreto"}
GOOD = {"items": [{"id": 1, "user_right": True, "c": "wrong_answer"}], "journal_entry": "Revisada."}


def job():
    return {"job_id": 7, "type": "verify_flagged", "profile": "verify", "attempt": 1,
            "input": DATA, "heartbeat_interval_s": 0.01, "output_schema": SCHEMA}


def test_flagged_clean_prompt_and_schema_retry():
    backend = FakeBackend([ChatResult('{}', 'stop'), ChatResult(json.dumps(GOOD), 'stop')])
    core = FakeCore(job())
    make_worker(core, backend, "verify").run_once()
    assert core.results[0][1] == GOOD and not core.failures
    assert "secreto" not in json.dumps(backend.messages[0])
    assert all(f"RV-{i}:" in backend.messages[0][0]["content"] for i in range(1, 6))
    assert "validación" in backend.messages[1][-1]["content"]
    assert core.results[0][2]["prompt_id"] == "qv.flagged"
    assert core.results[0][2]["prompt_version"] == 1
    assert "verify_flagged" in HANDLERS


@pytest.mark.parametrize("items", [[], [GOOD["items"][0]] * 2,
    [{"id": 2, "user_right": False, "c": None}],
    [{"id": 1, "user_right": False, "c": "ambiguous"}],
    [{"id": 1, "user_right": True, "c": None}]])
def test_flagged_semantic_invariants(items):
    invalid = json.dumps({"items": items, "journal_entry": "Revisada."})
    core = FakeCore(job())
    make_worker(core, FakeBackend([ChatResult(invalid, 'stop')] * 2), "verify").run_once()
    assert not core.results and core.failures[0][1] == "invalid_output"


def test_flagged_without_journal_key_like_the_core_sends():
    """El lote mezcla asignaturas: el Core no envía `journal` en verify_flagged."""
    data = {key: value for key, value in DATA.items() if key != "journal"}
    task = {**job(), "input": data}
    backend = FakeBackend([ChatResult(json.dumps(GOOD), 'stop')])
    core = FakeCore(task)
    make_worker(core, backend, "verify").run_once()
    assert core.results[0][1] == GOOD and not core.failures
