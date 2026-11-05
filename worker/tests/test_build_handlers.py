import json

import pytest

from flashback_core.services.schemas import build_schema
from flashback_worker.__main__ import HANDLERS, Worker
from flashback_worker.backends.base import ChatResult
from flashback_worker.config import Settings
from flashback_worker.profiles import JOB_PROFILES
from flashback_worker.validate import validate
from test_worker import FakeBackend, FakeCore, make_worker


UNIT = {"id": 1, "heading_path": ["Raíz"], "content": "Contenido íntegro de la fuente."}
JOURNAL = "Convenciones del diario"
CASES = [
    ("build_inventory", {"build_id": "b1", "units": [{**UNIT, "tokens": 12}], "language": "es"},
     {"units": [{"id": 1, "concepts": ["concepto"], "summary": "Resumen"}]}, "cada unidad"),
    ("build_outline", {"build_id": "b1", "inventories": [{"unit_id": 1, "heading_path": ["Raíz"], "tokens": 12, "concepts": ["concepto"], "summary": "Resumen"}], "missing_unit_ids": [1], "round": 2, "structure": "preserve", "language": "es", "title_hint": "Pista"},
     {"topics": [{"title": "Tema", "objective": "Objetivo", "unit_ids": [1], "prerequisites": [], "needs_reference": True, "reference_hints": ["pista"]}], "discarded": []}, "SOLO esas unidades"),
    ("build_refs", {"build_id": "b1", "topic": {"title": "Tema", "objective": "Objetivo", "reference_hints": ["pista"]}, "candidates": [{"unit_id": 1, "heading_path": ["Raíz"], "content": UNIT["content"]}]},
     {"selected": [{"unit_id": 1, "reason": "Amplía"}]}, "contenido completo"),
    ("build_section", {"build_id": "b1", "topic": {"index": 1, "title": "Tema", "objective": "Objetivo", "prerequisites": []}, "base_units": [UNIT], "reference_units": [], "glossary": ["glosario"], "previous_titles": ["Anterior"], "structure": "preserve", "language": "es", "existing_markdown": "Texto previo"},
     {"markdown": "## Tema\nContenido", "defines": [], "gaps": [], "conflicts": [], "used_units": [1]}, "sin perder su contenido anterior"),
    ("build_integrate", {"build_id": "b1", "existing_index": [{"heading_path": ["Raíz"], "first_300_chars": "Texto", "tokens": 10}], "new_units": [{"id": 1, "heading_path": ["Raíz"], "tokens": 12, "concepts": ["concepto"], "summary": "Resumen"}], "language": "es"},
     {"classifications": [{"unit_id": 1, "class": "amplía", "section_path": "Raíz"}], "new_topics": []}, "una clasificación por unit_id"),
    ("build_fix", {"build_id": "b1", "heading_path": ["Raíz"], "markdown": "Texto anterior", "lint_issues": [{"id": "ST-4", "severity": "warn", "message": "Aviso"}], "reviewer_quotes": ["cita"], "reviewer_categories": ["error"], "units": [UNIT], "language": "es"},
     {"markdown": "## Tema\nContenido corregido"}, "sin perder información"),
    ("verify_notes", {"build_id": "b1", "sections": [{"id": "s1", "heading_path": ["Raíz"], "markdown": "Texto", "units": [UNIT]}], "language": "es"},
     {"sections": [{"id": "s1", "v": "bad", "c": ["error"], "q": ["Texto"]}]}, "TEXTO COMPLETO"),
]


@pytest.mark.parametrize("kind,data,output,rule", CASES, ids=[case[0] for case in CASES])
def test_build_handler_contract_and_retry(kind, data, output, rule):
    data = {**data, "journal": JOURNAL}
    output = {**output, "journal_entry": "Trabajo realizado."}
    schema = build_schema(kind)
    assert validate(json.dumps(output), schema)[1] == []
    profile = JOB_PROFILES[kind]
    job = {"job_id": 7, "type": kind, "profile": profile, "attempt": 1, "input": data,
           "heartbeat_interval_s": 0.01, "output_schema": schema}
    backend = FakeBackend([ChatResult('{}', 'stop'), ChatResult(json.dumps(output), 'stop')])
    core = FakeCore(job)
    make_worker(core, backend, profile).run_once()
    assert len(core.results) == 1 and not core.failures
    system, user = backend.messages[0]
    assert rule in system["content"]
    assert all(f"SY-{n}:" in system["content"] and f"ST-{n}:" in system["content"] for n in range(1, 9))
    assert json.loads(user["content"].split('\n', 1)[1]) == data
    assert "validación" in backend.messages[1][-1]["content"] and "required property" in backend.messages[1][-1]["content"]
    run = core.results[0][2]
    assert (run["prompt_id"], run["prompt_version"]) == (f"build.{kind.removeprefix('build_') if kind != 'verify_notes' else 'verify'}", 1)


def test_announcement_and_clean_verification_context():
    class ClaimCore(FakeCore):
        def claim(self, profiles, types, capabilities):
            self.claimed = (profiles, types)
            return {"job": None}

    core = ClaimCore(None)
    Worker(Settings(), {"build": {}, "verify": {}}, {"build": FakeBackend(), "verify": FakeBackend()}, core).run_once()
    profiles, types = core.claimed
    assert profiles == ["build", "verify"]
    assert set(types) == {kind for kind in HANDLERS if JOB_PROFILES[kind] in profiles}
    assert {case[0] for case in CASES} <= set(types)
    _, messages = HANDLERS["verify_notes"].prepare({"build_id": "b1", "sections": [{"id": "s1", "heading_path": [], "markdown": "m", "units": [UNIT], "previous_verdict": "bad"}], "language": "es", "journal": JOURNAL, "previous_review": "bad"})
    data = json.loads(messages[1]["content"].split('\n', 1)[1])
    assert "previous_review" not in data and "previous_verdict" not in data["sections"][0]
    assert data["sections"][0]["units"] == [UNIT]


def test_build_section_uses_low_temperature_and_reasoning():
    kind, data, output, _ = CASES[3]
    job = {"job_id": 7, "type": kind, "profile": "build", "attempt": 1, "input": data,
           "heartbeat_interval_s": 0.01, "output_schema": build_schema(kind)}

    class CapturingBackend(FakeBackend):
        def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
            self.options = (params, enable_thinking)
            return super().chat(messages, schema, params, enable_thinking, on_progress, should_cancel)

    backend = CapturingBackend([ChatResult(json.dumps({**output, "journal_entry": "Hecho"}), "stop")])
    core = FakeCore(job)
    worker = make_worker(core, backend)
    worker.profiles["build"].update(params={"temperature": 0.9}, enable_thinking=False)
    worker.run_once()
    assert backend.options == ({"temperature": 0.1}, True)
    assert core.results[0][2]["params"]["temperature"] == 0.1
