"""Revisor externo mediante codex exec, sin sesión persistente."""
import json
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from .base import Cancelled, ChatResult, LLMBackend


class CodexCLIBackend(LLMBackend):
    def __init__(self, model, timeout_s=300, context_size=128000, executable="codex", effort=""):
        if not model or float(timeout_s) <= 0 or int(context_size) <= 0:
            raise ValueError("codex_cli requiere model, timeout_s y context_size válidos")
        self.model, self.timeout_s, self._context_size = model, float(timeout_s), int(context_size)
        self.executable = executable
        if effort and effort not in ("minimal", "low", "medium", "high", "xhigh"):
            raise ValueError("effort debe ser minimal, low, medium, high o xhigh")
        self.effort = effort

    def health(self):
        try:
            return all(subprocess.run([self.executable, *args], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                      timeout=5, check=False).returncode == 0
                       for args in (("--version",), ("login", "status")))
        except (OSError, subprocess.TimeoutExpired):
            return False

    def count_tokens(self, text):
        return None

    def context_size(self):
        return self._context_size

    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
        if should_cancel():
            raise Cancelled()
        with tempfile.TemporaryDirectory(prefix="flashback-codex-") as directory:
            root = Path(directory)
            schema_path, output_path = root / "schema.json", root / "result.json"
            schema_path.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
            prompt = "\n\n".join(f"[{message['role']}]\n{message['content']}" for message in messages)
            command = [self.executable, "-a", "never", "exec", "--sandbox", "read-only", "--model", self.model,
                       *(["-c", f'model_reasoning_effort="{self.effort}"'] if self.effort else []),
                       "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                       "--output-schema", str(schema_path), "--output-last-message", str(output_path), "--json", "-"]
            start = time.monotonic()
            with tempfile.TemporaryFile(mode="w+b") as prompt_file, tempfile.TemporaryFile(mode="w+b") as events:
                prompt_file.write(prompt.encode("utf-8"))
                prompt_file.seek(0)
                process = subprocess.Popen(command, cwd=directory, stdin=prompt_file, stdout=events,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
                try:
                    while process.poll() is None:
                        if should_cancel():
                            raise Cancelled()
                        if time.monotonic() - start >= self.timeout_s:
                            raise TimeoutError("codex exec agotó el tiempo límite")
                        time.sleep(0.05)
                    if should_cancel():
                        raise Cancelled()
                    if process.returncode != 0:
                        raise RuntimeError(f"codex exec terminó con código {process.returncode}")
                    try:
                        result = output_path.read_text(encoding="utf-8")
                        parsed = json.loads(result)
                        Draft202012Validator(schema).validate(parsed)
                    except (OSError, ValueError, UnicodeError, ValidationError) as exc:
                        raise RuntimeError("codex exec devolvió una salida JSON inválida") from exc
                    events.seek(0)
                    tokens_in = tokens_out = 0
                    for line in events:
                        try:
                            event = json.loads(line)
                            if event.get("type") == "turn.completed":
                                usage = event.get("usage") or {}
                                tokens_in = int(usage.get("input_tokens") or 0)
                                tokens_out = int(usage.get("output_tokens") or 0)
                        except (ValueError, TypeError, AttributeError):
                            continue
                    on_progress(tokens_out, tokens_out / max(time.monotonic() - start, 0.001))
                    return ChatResult(result, "stop", tokens_in, tokens_out)
                finally:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
