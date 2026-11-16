import json
import time

from sqlalchemy import select
from starlette.testclient import TestClient

from flashback_core.config import Settings as CoreSettings
from flashback_core.db import init_db
from flashback_core.main import create_app
from flashback_core.models import CourseJournalEntry, Question
from flashback_worker.__main__ import Worker
from flashback_worker.backends.base import Cancelled, ChatResult
from flashback_worker.config import Settings
from flashback_worker.core_client import CoreClient


class FakeBackend:
    def __init__(self, responses=None, wait=False):
        self.responses = list(responses or [])
        self.messages = []
        self.wait = wait

    def count_tokens(self, text):
        return 10

    def context_size(self):
        return 32768

    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
        self.messages.append(messages)
        if self.wait:
            while not should_cancel():
                time.sleep(0.005)
            raise Cancelled()
        return self.responses.pop(0)


class FakeCore:
    def __init__(self, job, cancel=False):
        self.job, self.cancel = job, cancel
        self.results, self.failures, self.releases = [], [], []

    def claim(self, profiles, types, capabilities):
        return {"job": self.job}

    def heartbeat(self, job_id, progress):
        return {"cancel_requested": self.cancel}

    def release(self, job_id):
        self.releases.append(job_id)

    def fail(self, *args):
        self.failures.append(args)

    def result(self, *args):
        self.results.append(args)


def make_job():
    return {"job_id": 7, "type": "journal_compact", "profile": "build", "attempt": 1,
            "input": {"journal": "Anterior"}, "heartbeat_interval_s": 0.01,
            "output_schema": {"type": "object", "required": ["journal", "journal_entry"],
                              "properties": {"journal": {"type": "string"}, "journal_entry": {"type": "string"}}}}


def make_worker(core, backend, profile="build"):
    profiles = {profile: {"backend_config": {"type": "openai_chat"}, "model": "fake", "params": {}}}
    return Worker(Settings(worker_id="worker", min_free_tokens=8192), profiles, {profile: backend}, core)


def test_validation_retry_includes_error():
    backend = FakeBackend([ChatResult('{"journal": "x"}', "stop"),
                           ChatResult('{"journal": "x", "journal_entry": "Compactado"}', "stop")])
    core = FakeCore(make_job())
    make_worker(core, backend).run_once()
    assert len(core.results) == 1 and not core.failures
    assert "journal_entry" in backend.messages[1][-1]["content"]
    assert "validación" in backend.messages[1][-1]["content"]


def test_heartbeat_cancellation_releases():
    core = FakeCore(make_job(), cancel=True)
    make_worker(core, FakeBackend(wait=True)).run_once()
    assert core.releases == [7] and not core.results and not core.failures


def test_length_is_retryable_and_no_partial_result():
    core = FakeCore(make_job())
    make_worker(core, FakeBackend([ChatResult('{"journal":', "length")])).run_once()
    assert core.failures[0][1:4] == ("length", "El modelo agotó el contexto", True)
    assert not core.results


def test_real_core_claim_to_result(tmp_path):
    settings = CoreSettings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir()
    settings.devices_path.write_text("admin-token admin\nworker-token worker\n")
    settings.chunk_min_tokens = 0
    app = create_app(settings)
    init_db(app.state.engine, settings)
    class Embedder:
        def embed(self, texts, kind="document"):
            return None
    app.state.embedder = Embedder()
    client = TestClient(app)
    admin = {"X-Device-Token": "admin-token"}
    assert client.post("/courses", json={"slug": "grafos", "name": "Grafos", "tags": []}, headers=admin).status_code == 201
    content = "# Grafos\n\nUn grafo es un conjunto de vértices unidos por aristas. " * 20
    response = client.post("/courses/grafos/documents", files={"file": ("notas.md", content.encode(), "text/markdown")}, headers=admin)
    assert response.status_code == 201, response.text
    doc = response.json()
    assert client.put("/admin/queue", json={"mode": "drain"}, headers=admin).status_code == 200
    response = client.post("/generation", json={"document_ids": [doc["id"]]}, headers=admin)
    assert response.status_code == 200 and response.json()["enqueued"] > 0
    output = {"questions": [{"statement": "¿Qué une las aristas de un grafo?", "answer": "Vértices",
                             "distractors": ["Colores", "Matrices", "Pesos", "Caminos", "Árboles"],
                             "explanation": "Las aristas conectan los vértices de un grafo y representan relaciones entre ellos. Por eso, al dibujarlo, cada línea indica qué pares de nodos están vinculados, y esa información no depende de la posición ni del tamaño del dibujo.", "kind": "concept", "difficulty": 1}],
              "skipped_reason": None, "journal_entry": "Se generó una pregunta sobre grafos."}
    backend = FakeBackend([ChatResult(json.dumps(output), "stop", 120, 50)])
    core = CoreClient("http://testserver", "worker-token", "test-worker", client=client)
    make_worker(core, backend, "generate").run_once()
    with app.state.session_factory() as session:
        question = session.scalar(select(Question))
        entry = session.scalar(select(CourseJournalEntry))
        assert question is not None and question.run_id is not None
        assert question.status == "pending_verification"
        question_id = question.id
        assert entry is not None and entry.entry == output["journal_entry"]
    verdict = {"items": [{"id": question_id, "v": "ok", "c": None, "dup_of": None}],
               "journal_entry": "Pregunta verificada."}
    reviewer = FakeBackend([ChatResult(json.dumps(verdict), "stop", 90, 20)])
    make_worker(core, reviewer, "verify").run_once()
    with app.state.session_factory() as session:
        assert session.get(Question, question_id).status == "active"
    assert "RV-6" in reviewer.messages[0][0]["content"]


def test_streaming_schema_reasoning_and_usage():
    import httpx
    from flashback_worker.backends.openai_chat import OpenAIChatBackend
    seen = []
    def respond(request):
        payload = json.loads(request.content)
        seen.append(payload)
        events = [
            {"choices": [{"delta": {"reasoning_content": "Pensando"}, "finish_reason": None}]},
            {"choices": [{"delta": {"content": '{"ok":true}'}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 8}},
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n")
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    backend = OpenAIChatBackend("http://llm/v1", "modelo", async_client=client)
    progress = []
    result = backend.chat([{"role": "user", "content": "hola"}], {"type": "object"}, {"temperature": 0.3}, True,
                          lambda count, speed: progress.append((count, speed)), lambda: False)
    assert result.text == '{"ok":true}' and result.finish_reason == "stop"
    assert (result.tokens_in, result.tokens_out) == (12, 8)
    assert seen[0]["stream"] and seen[0]["response_format"]["type"] == "json_schema"
    assert seen[0]["chat_template_kwargs"]["enable_thinking"] is True and "max_tokens" not in seen[0]
    assert progress[-1][0] == 8


def test_core_422_rejection_calls_fail():
    from flashback_worker.core_client import CoreError
    class RejectingCore(FakeCore):
        def result(self, *args):
            raise CoreError(422, "invalid_output", "inválido", {"errors": ["regla incumplida"]})
    core = RejectingCore(make_job())
    backend = FakeBackend([ChatResult('{"journal":"x","journal_entry":"Compactado"}', "stop")])
    make_worker(core, backend).run_once()
    assert core.failures[0][1] == "invalid_output" and "regla incumplida" in core.failures[0][2]
    assert core.failures[0][3] is False


def test_budget_failure_preserves_input():
    core = FakeCore(make_job())
    backend = FakeBackend()
    backend.context_size = lambda: 8192
    make_worker(core, backend).run_once()
    assert core.failures[0][1] == "input_too_large" and not backend.messages and not core.results


def test_streaming_cancel_before_response_headers():
    import asyncio
    import threading
    import httpx
    import pytest
    from flashback_worker.backends.openai_chat import OpenAIChatBackend
    cancelled = threading.Event()
    entered = threading.Event()
    closed = threading.Event()
    async def respond(request):
        entered.set()
        try:
            await asyncio.sleep(30)
        finally:
            closed.set()
    backend = OpenAIChatBackend("http://llm/v1", async_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    def cancel():
        assert entered.wait(2)
        cancelled.set()
    thread = threading.Thread(target=cancel)
    thread.start()
    with pytest.raises(Cancelled):
        backend.chat([], {"type": "object"}, {}, True, lambda *_: None, cancelled.is_set)
    thread.join()
    assert closed.is_set()


def test_journal_compaction_asks_for_half_of_the_limit():
    from flashback_worker.handlers import journal_compact

    template, messages = journal_compact.prepare({"journal": "x", "entries": [], "max_tokens": 2000})
    payload = json.loads(messages[1]["content"].split("\n", 1)[1])
    assert (payload["objetivo_tokens"], payload["objetivo_caracteres"]) == (1000, 4000)
    assert template.VERSION == 2 and "objetivo_caracteres" in messages[0]["content"]


class MultiCore:
    """Core de pruebas apto para varios hilos: reparte cada trabajo una sola vez."""

    def __init__(self, jobs):
        import threading
        self.jobs, self.lock = list(jobs), threading.Lock()
        self.results, self.failures, self.releases, self.claims = [], [], [], []

    def claim(self, profiles, types, capabilities):
        with self.lock:
            self.claims.append(tuple(profiles))
            return {"job": self.jobs.pop(0)} if self.jobs else {"job": None, "retry_after_s": 5}

    def heartbeat(self, job_id, progress):
        return {"cancel_requested": False}

    def release(self, job_id):
        with self.lock:
            self.releases.append(job_id)

    def fail(self, *args):
        with self.lock:
            self.failures.append(args)

    def result(self, *args):
        with self.lock:
            self.results.append(args)


def test_concurrency_runs_several_jobs_at_the_same_time():
    import threading
    from flashback_worker.backends.base import LLMBackend

    class Barrier(LLMBackend):
        """Solo responde cuando hay dos llamadas simultáneas: en secuencial la segunda nunca llega y falla."""
        def __init__(self):
            self.barrier = threading.Barrier(2, timeout=5)

        def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
            self.barrier.wait()
            return ChatResult('{"journal": "x", "journal_entry": "ok"}', "stop")

        def health(self): return True
        def count_tokens(self, text): return None
        def context_size(self): return 100000

    jobs = [{**make_job(), "job_id": 1}, {**make_job(), "job_id": 2}]
    core = MultiCore(jobs)
    profiles = {"build": {"backend_config": {"type": "openai_chat"}, "model": "fake", "params": {}, "concurrency": 2}}
    worker = Worker(Settings(worker_id="worker", min_free_tokens=8192), profiles, {"build": Barrier()}, core)
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 8
    while len(core.results) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    worker.shutdown.set()
    thread.join(5)
    assert sorted(result[0] for result in core.results) == [1, 2] and not core.failures


def test_usage_pause_only_affects_the_limited_profile():
    from flashback_worker.backends.base import BackendUnavailable, LLMBackend

    class Limited(LLMBackend):
        def chat(self, *args): raise BackendUnavailable("límite", 300)
        def health(self): return True
        def count_tokens(self, text): return None
        def context_size(self): return 100000

    from test_verify_flagged import job as flagged_job
    core = MultiCore([flagged_job()])
    profiles = {name: {"backend_config": {"type": "openai_chat"}, "model": "fake", "params": {}} for name in ("build", "verify")}
    worker = Worker(Settings(worker_id="worker", min_free_tokens=8192), profiles,
                    {"build": FakeBackend([]), "verify": Limited()}, core)
    delay = worker.run_once("verify")
    assert 250 <= delay <= 300 and core.releases == [7]
    calls = len(core.claims)
    assert worker.run_once("verify") > 200 and len(core.claims) == calls  # en pausa: no reclama
    worker.run_once("build")
    assert core.claims[-1] == ("build",)  # el otro perfil sigue trabajando


def test_concurrency_setting_is_validated(tmp_path):
    import pytest
    from flashback_worker.config import Settings as WorkerSettings, load_profiles

    def load(value):
        path = tmp_path / "p.yaml"
        path.write_text(f"backends:\n  l:\n    type: openai_chat\nprofiles:\n  generate:\n    backend: l\n    concurrency: {value}\n")
        return load_profiles(WorkerSettings(profiles_file=str(path)))

    assert load(3)["generate"]["concurrency"] == 3
    for bad in (0, -1, 17, "'dos'"):
        with pytest.raises(ValueError, match="concurrency"):
            load(bad)


def test_improve_explanation_job_is_handled_with_the_generate_profile():
    from flashback_worker.handlers import improve_explanation
    from flashback_worker.profiles import JOB_PROFILES

    assert JOB_PROFILES["improve_explanation"] == "generate"
    data = {"question_id": "q1", "statement": "¿Qué estructura usa BFS?", "answer": "Cola", "distractors": ["Pila"],
            "explanation": "FIFO.", "heading_path": "Grafos > BFS", "content": "BFS visita por niveles.", "language": "es"}
    template, messages = improve_explanation.prepare(data)
    assert template.ID == "qg.explain" and template.VERSION == 1
    system, user = messages[0]["content"], messages[1]["content"]
    assert "explicación" in system and "250" in system and "450" in system
    assert "BFS visita por niveles." in user and "FIFO." in user


def test_improve_explanation_runs_end_to_end_with_fake_backend():
    job = {"job_id": 9, "type": "improve_explanation", "profile": "generate", "attempt": 1, "heartbeat_interval_s": 0.01,
           "input": {"question_id": "q1", "statement": "¿Qué estructura usa BFS?", "answer": "Cola", "distractors": ["Pila"],
                     "explanation": "FIFO.", "heading_path": "", "content": "", "language": "es"},
           "output_schema": {"type": "object", "required": ["explanation", "journal_entry"],
                             "properties": {"explanation": {"type": "string"}, "journal_entry": {"type": "string"}}}}
    backend = FakeBackend([ChatResult(json.dumps({"explanation": "x" * 200, "journal_entry": "Mejorada."}), "stop")])
    core = FakeCore(job)
    make_worker(core, backend, "generate").run_once()
    assert len(core.results) == 1 and not core.failures


def test_link_parents_handler_sends_candidates_as_data():
    from flashback_worker.handlers import link_parents
    template, messages = link_parents.prepare({"nodes": [{"id": "n1"}], "journal": "no"})
    assert template.ID == "nodes.link" and messages[0]["role"] == "system" and "n1" in messages[1]["content"]
    assert "journal" not in messages[1]["content"]


def test_fix_and_node_question_prompts_use_general_knowledge_for_explanations():
    from flashback_worker.prompts import node_question, question_fix
    assert question_fix.ID == "qg.fix" and question_fix.VERSION == 3
    for needle in ("verifier_note", "bad_explanation", "bad_distractor", "conocimiento general", "QG-8", "items"):
        assert needle in question_fix.SYSTEM
    assert node_question.ID == "qg.node" and node_question.VERSION == 4
    assert "conocimiento general" in node_question.SYSTEM and "tabla comparativa" in node_question.SYSTEM


def test_verifier_keeps_rv5_strict_but_accepts_general_knowledge_in_explanations():
    from flashback_worker.prompts import question_verification
    assert question_verification.ID == "qv.verify" and question_verification.VERSION == 3
    text = question_verification.SYSTEM
    assert "debe aportar el porqué" in text and "bad_explanation" in text  # RV-5 sigue exigiendo el porqué
    assert "conocimiento general correcto" in text and "NO es motivo de rechazo" in text
