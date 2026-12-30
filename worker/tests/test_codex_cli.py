import json
import os
import threading
import time

import pytest

from flashback_worker.backends.base import Cancelled
from flashback_worker.backends.codex_cli import CodexCLIBackend
from flashback_worker.config import Settings, load_profiles
from flashback_worker.profiles import build_backends
from test_worker import FakeCore, make_worker
from test_verify_flagged import GOOD, job


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))  # el directorio fijo de codex no debe tocar el HOME real
    path = tmp_path / "codex"
    log = tmp_path / "call.json"
    path.write_text('''#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
if args == ["--version"] or args == ["login", "status"]:
    sys.exit(1 if os.environ.get("FAKE_HEALTH_FAIL") == " ".join(args) else 0)
prompt = sys.stdin.read()
pathlib.Path(os.environ["FAKE_LOG"]).write_text(json.dumps({"args": args, "cwd": os.getcwd(), "prompt": prompt, "pid": os.getpid(), "schema": json.loads(pathlib.Path(args[args.index("--output-schema") + 1]).read_text())}))
if os.environ.get("FAKE_ERROR"):
    print(json.dumps({"type": "error", "message": os.environ["FAKE_ERROR"]}), flush=True)
    print(json.dumps({"type": "turn.failed", "error": {"message": os.environ["FAKE_ERROR"]}}), flush=True)
    sys.exit(1)
if os.environ.get("FAKE_RUNAWAY"):
    flag = os.environ.get("FAKE_RUNAWAY_FLAG")
    if not (flag and pathlib.Path(flag).exists()):
        if flag:
            pathlib.Path(flag).write_text("x")
        def sse(text):
            sys.stderr.write("2026-11-11T15:14:50Z TRACE codex_api::sse::responses: SSE event: "
                             + json.dumps({"type": "response.output_text.delta", "delta": text}) + "\\n")
            sys.stderr.flush()
        sse('{"statement":"x","distractors":["a"')
        for _ in range(500):
            sse("  \\t")
            time.sleep(0.01)
        time.sleep(30)
print(json.dumps({"type": "thread.started"}), flush=True)
print("websocket abierto", file=sys.stderr, flush=True)
if os.environ.get("FAKE_SLOW"):
    time.sleep(30)
pathlib.Path(args[args.index("--output-last-message") + 1]).write_text(os.environ["FAKE_OUTPUT"])
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 21, "output_tokens": 7}}))
''')
    path.chmod(0o755)
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_OUTPUT", json.dumps(GOOD))
    return path, log


def test_invocation_and_valid_worker_result(fake_codex, tmp_path):
    executable, log = fake_codex
    backend = CodexCLIBackend("economic-model", executable=str(executable))
    core = FakeCore(job())
    make_worker(core, backend, "verify").run_once()
    assert core.results[0][1] == GOOD and not core.failures
    assert (core.results[0][2]["tokens_in"], core.results[0][2]["tokens_out"]) == (21, 7)
    call = json.loads(log.read_text())
    args = call["args"]
    assert args[:3] == ["-a", "never", "exec"]
    for option in ("--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--json"):
        assert option in args
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--model") + 1] == "economic-model"
    assert args[-1] == "-" and "Pregunta" in call["prompt"]
    assert call["schema"] == job()["output_schema"]
    assert call["cwd"] == str(tmp_path / "cache" / "flashback" / "codex-cwd") and os.path.isdir(call["cwd"])  # fijo: mantiene la caché del prompt


def test_random_workdir_is_removed_after_the_call(fake_codex, tmp_path):
    executable, log = fake_codex
    backend = CodexCLIBackend("economic-model", executable=str(executable), workdir="random")
    core = FakeCore(job())
    make_worker(core, backend, "verify").run_once()
    call = json.loads(log.read_text())
    assert "flashback-codex-" in call["cwd"] and not os.path.exists(call["cwd"])


@pytest.mark.parametrize("response", ["no es JSON", '{}'])
def test_invalid_output_is_retryable(fake_codex, monkeypatch, response):
    monkeypatch.setenv("FAKE_OUTPUT", response)
    core = FakeCore(job())
    make_worker(core, CodexCLIBackend("model", executable=str(fake_codex[0])), "verify").run_once()
    assert not core.results and core.failures[0][1] == "backend_error" and core.failures[0][3] is True


def test_timeout_is_retryable(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW", "1")
    core = FakeCore(job())
    make_worker(core, CodexCLIBackend("model", timeout_s=0.15, executable=str(fake_codex[0])), "verify").run_once()
    assert not core.results and core.failures[0][3] is True
    pid = json.loads(fake_codex[1].read_text())["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_timeout_reports_what_codex_did(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW", "1")
    core = FakeCore(job())
    make_worker(core, CodexCLIBackend("model", timeout_s=0.5, executable=str(fake_codex[0])), "verify").run_once()
    message = core.failures[0][2]
    assert "tiempo límite" in message and "thread.started" in message and "websocket abierto" in message


def test_cancel_kills_process(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_SLOW", "1")
    backend = CodexCLIBackend("model", executable=str(fake_codex[0]))
    cancelled = threading.Event()
    def cancel_after_start():
        deadline = time.monotonic() + 3
        while not fake_codex[1].exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        cancelled.set()
    thread = threading.Thread(target=cancel_after_start)
    thread.start()
    with pytest.raises(Cancelled):
        backend.chat([], {"type": "object"}, {}, False, lambda *_: None, cancelled.is_set)
    thread.join()
    pid = json.loads(fake_codex[1].read_text())["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_health(fake_codex, monkeypatch):
    backend = CodexCLIBackend("model", executable=str(fake_codex[0]))
    assert backend.health()
    for command in ("--version", "login status"):
        monkeypatch.setenv("FAKE_HEALTH_FAIL", command)
        assert not backend.health()
    assert not CodexCLIBackend("model", executable="/no/existe/codex").health()


@pytest.mark.parametrize("profile", ["generate", "build"])
def test_codex_requires_allow_external_for_other_profiles(tmp_path, profile):
    config = tmp_path / "profiles.yaml"
    config.write_text(f"backends:\n  remote:\n    type: codex_cli\nprofiles:\n  {profile}:\n    backend: remote\n    model: modelo\n")
    with pytest.raises(ValueError, match="allow_external"):
        load_profiles(Settings(profiles_file=str(config)))
    with pytest.raises(ValueError, match="allow_external"):
        build_backends({profile: {"backend_config": {"type": "codex_cli"}}})


@pytest.mark.parametrize("profile", ["generate", "build"])
def test_codex_allowed_with_explicit_opt_in_and_effort(tmp_path, profile):
    config = tmp_path / "profiles.yaml"
    config.write_text(f"backends:\n  remote:\n    type: codex_cli\n    allow_external: true\nprofiles:\n  {profile}:\n    backend: remote\n    model: modelo\n    effort: high\n")
    backend = build_backends(load_profiles(Settings(profiles_file=str(config))))[profile]
    assert backend.model == "modelo" and backend.effort == "high"


def test_effort_is_passed_to_codex_and_validated(fake_codex):
    executable, log = fake_codex
    make_worker(FakeCore(job()), CodexCLIBackend("m", executable=str(executable), effort="xhigh"), "verify").run_once()
    args = json.loads(log.read_text())["args"]
    assert args[args.index("-c") + 1] == 'model_reasoning_effort="xhigh"'
    with pytest.raises(ValueError, match="effort"):
        CodexCLIBackend("m", effort="turbo")


def test_verify_configuration_and_warning(tmp_path, caplog):
    config = tmp_path / "profiles.yaml"
    config.write_text("backends:\n  remote:\n    type: codex_cli\nprofiles:\n  verify:\n    backend: remote\n    model: modelo\n    timeout_s: 12\n")
    backend = build_backends(load_profiles(Settings(profiles_file=str(config))))["verify"]
    assert backend.model == "modelo" and backend.timeout_s == 12
    assert "servicio externo" in caplog.text


def test_executable_can_be_configured(tmp_path):
    config = tmp_path / "profiles.yaml"
    config.write_text("backends:\n  remote:\n    type: codex_cli\n    executable: /opt/codex/bin/codex\nprofiles:\n  verify:\n    backend: remote\n    model: modelo\n")
    assert build_backends(load_profiles(Settings(profiles_file=str(config))))["verify"].executable == "/opt/codex/bin/codex"


def test_http_transport_declares_provider_with_short_idle_timeout(fake_codex):
    executable, log = fake_codex
    backend = CodexCLIBackend("m", executable=str(executable), transport="http", stream_idle_timeout_s=45)
    core = FakeCore(job())
    make_worker(core, backend, "verify").run_once()
    args = json.loads(log.read_text())["args"]
    assert 'model_provider="flashback-chatgpt"' in args
    provider = next(a for a in args if a.startswith("model_providers.flashback-chatgpt="))
    assert "stream_idle_timeout_ms=45000" in provider and "supports_websockets=false" in provider


def test_default_transport_adds_no_provider_and_values_are_validated(fake_codex):
    executable, log = fake_codex
    make_worker(FakeCore(job()), CodexCLIBackend("m", executable=str(executable)), "verify").run_once()
    assert not any("model_provider" in a for a in json.loads(log.read_text())["args"])
    for bad in ({"transport": "ws"}, {"stream_idle_timeout_s": 0}):
        with pytest.raises(ValueError):
            CodexCLIBackend("m", **bad)


def test_usage_limit_releases_the_job_and_pauses_the_worker(fake_codex, monkeypatch):
    from datetime import datetime, timedelta
    reset = (datetime.now() + timedelta(minutes=5)).strftime("%I:%M %p")  # la hora de reinicio es relativa al reloj real
    monkeypatch.setenv("FAKE_ERROR", f"You\u2019ve hit your usage limit. Upgrade to Pro or try again at {reset}.")
    core = FakeCore(job())
    worker = make_worker(core, CodexCLIBackend("model", executable=str(fake_codex[0])), "verify")
    delay = worker.run_once()
    assert core.releases == [7] and not core.failures and not core.results
    assert 60 <= delay <= 400


def test_other_codex_errors_report_the_message(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_ERROR", "El modelo no existe")
    core = FakeCore(job())
    make_worker(core, CodexCLIBackend("model", executable=str(fake_codex[0])), "verify").run_once()
    assert not core.releases and core.failures[0][1] == "backend_error" and "El modelo no existe" in core.failures[0][2]


def test_usage_limit_wait_is_read_from_the_message():
    from datetime import datetime
    from flashback_worker.backends.codex_cli import usage_limit_wait
    now = datetime(2026, 11, 10, 23, 14, 0)
    assert usage_limit_wait("try again at 11:19 PM.", now) == 5 * 60 + 30
    assert usage_limit_wait("try again at 9:05 AM", now) == (9 * 3600 + 5 * 60 + 24 * 3600 - (23 * 3600 + 14 * 60)) + 30
    assert usage_limit_wait("sin hora", now) == 600
    just_after = datetime(2026, 11, 16, 17, 9, 31)
    assert usage_limit_wait("try again at 5:09 PM", just_after) == 60  # la hora citada pasó hace segundos: reintentar pronto
    assert usage_limit_wait("try again at 5:09 PM", datetime(2026, 11, 16, 17, 30, 0)) == 12 * 3600  # pasó hace rato: es la de mañana


def timed(function):
    start = time.monotonic()
    function()
    return time.monotonic() - start


def test_runaway_whitespace_is_aborted_early_and_retried_in_place(fake_codex, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_RUNAWAY", "1")
    monkeypatch.setenv("FAKE_RUNAWAY_FLAG", str(tmp_path / "ya-desbocado"))
    backend = CodexCLIBackend("m", executable=str(fake_codex[0]), transport="http", timeout_s=20,
                              runaway_whitespace=30, runaway_retries=1)
    core = FakeCore(job())
    elapsed = timed(lambda: make_worker(core, backend, "verify").run_once())
    assert len(core.results) == 1 and not core.failures
    assert elapsed < 10  # sin la guarda, el primer intento dormiría 30 s


def test_persistent_runaway_fails_with_a_readable_message(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_RUNAWAY", "1")
    backend = CodexCLIBackend("m", executable=str(fake_codex[0]), transport="http", timeout_s=20,
                              runaway_whitespace=30, runaway_retries=1)
    core = FakeCore(job())
    elapsed = timed(lambda: make_worker(core, backend, "verify").run_once())
    assert not core.results and core.failures[0][1] == "backend_error" and core.failures[0][3] is True
    assert "desbocada" in core.failures[0][2] and "espacios" in core.failures[0][2]
    assert elapsed < 12


def test_stream_watch_counts_blank_runs_across_events_and_ignores_other_lines():
    from flashback_worker.backends.codex_cli import StreamWatch

    def line(text):
        return ("x TRACE codex_api::sse::responses: SSE event: " + json.dumps({"type": "response.output_text.delta", "delta": text}) + "\n").encode()

    watch = StreamWatch(whitespace_limit=10)
    watch.feed(b"2026 INFO otra cosa sin SSE\n" + line('{"a":"b"') + line("   \n\t") + line("  "))
    assert watch.deltas == 3 and watch.blank_run == 7 and watch.verdict() is None
    watch.feed(line("     ")[:30])  # línea a medias: no se procesa todavía
    assert watch.deltas == 3
    watch.feed(line("     ")[30:])
    assert watch.blank_run == 12 and "12 espacios" in watch.verdict()
    watch.feed(line("x"))
    assert watch.blank_run == 0 and watch.verdict() is None and watch.summary().startswith("5 fragmentos")


def test_cacheable_schema_hides_job_specific_ids():
    from flashback_worker.backends.codex_cli import cacheable_schema
    ids = ["3f0c2a1e-8d4b-4c8e-9a6f-1b2c3d4e5f60", "9d1e7b22-5a43-4f0a-8c11-77aa0e6c2b99"]
    item = {"type": "object", "properties": {"node_id": {"enum": ids}, "kind": {"enum": ["ok", "bad"]}}}
    schema = {"type": "object", "properties": {"questions": {"type": "array", "minItems": 1, "maxItems": 2, "items": item},
                                               "other": {"type": "array", "maxItems": 3, "items": {"type": "string"}}}}
    result = cacheable_schema(schema)
    assert result["properties"]["questions"]["items"]["properties"]["node_id"] == {"type": "string", "minLength": 1}
    assert "maxItems" not in result["properties"]["questions"] and result["properties"]["questions"]["minItems"] == 1
    assert result["properties"]["questions"]["items"]["properties"]["kind"] == {"enum": ["ok", "bad"]}   # los enum de valores fijos se conservan
    assert result["properties"]["other"]["maxItems"] == 3
    other = {"type": "object", "properties": {"questions": {"type": "array", "minItems": 1, "maxItems": 5, "items": {**item, "properties": {**item["properties"], "node_id": {"enum": ["aaaaaaaa-0000-4000-8000-000000000000"]}}}}}}
    assert cacheable_schema(schema) == cacheable_schema(other["properties"]["questions"] and {**other, "properties": {**other["properties"], "other": schema["properties"]["other"]}})
    assert schema["properties"]["questions"]["maxItems"] == 2   # no se modifica el original


def test_codex_receives_cacheable_schema_but_output_is_validated_with_the_exact_one(fake_codex, monkeypatch):
    executable, log = fake_codex
    ids = ["3f0c2a1e-8d4b-4c8e-9a6f-1b2c3d4e5f60", "9d1e7b22-5a43-4f0a-8c11-77aa0e6c2b99"]
    schema = {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {"id": {"enum": ids}}}
    backend = CodexCLIBackend("m", executable=str(executable))
    monkeypatch.setenv("FAKE_OUTPUT", json.dumps({"id": ids[1]}))
    assert backend.chat([{"role": "user", "content": "x"}], schema, {}, False, lambda *a: None, lambda: False).text
    assert json.loads(log.read_text())["schema"]["properties"]["id"] == {"type": "string", "minLength": 1}   # lo que ve Codex
    monkeypatch.setenv("FAKE_OUTPUT", json.dumps({"id": "ffffffff-0000-4000-8000-000000000000"}))
    with pytest.raises(Exception, match="salida JSON inválida"):                           # lo que valida el Worker
        backend.chat([{"role": "user", "content": "x"}], schema, {}, False, lambda *a: None, lambda: False)
