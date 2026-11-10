"""Revisor externo mediante codex exec, sin sesión persistente."""
import json
import logging
import os
import re
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from .base import BackendUnavailable, Cancelled, ChatResult, LLMBackend

log = logging.getLogger(__name__)


def usage_limit_wait(message, now=None):
    """Segundos hasta que se restablece la cuota según «try again at 11:19 PM»; 600 si el mensaje no trae hora."""
    found = re.search(r"(\d{1,2}):(\d{2})\s*([AP]M)", message or "", re.I)
    if not found:
        return 600
    now = now or datetime.now()
    hour = int(found.group(1)) % 12 + (12 if found.group(3).upper() == "PM" else 0)
    target = now.replace(hour=hour, minute=int(found.group(2)), second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return int(min(max((target - now).total_seconds() + 30, 60), 12 * 3600))


def _error_messages(events):
    """Mensajes de los eventos `error` y `turn.failed` que codex escribe en su salida JSON."""
    events.flush()
    events.seek(0)
    found = []
    for line in events:
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            continue
        if event.get("type") == "error" and event.get("message"):
            found.append(str(event["message"]))
        elif event.get("type") == "turn.failed" and (event.get("error") or {}).get("message"):
            found.append(str(event["error"]["message"]))
    return list(dict.fromkeys(found))


def _diagnostics(events, errors, limit=12):
    """Resume qué había hecho codex: tipos de eventos JSON y últimas líneas de su registro."""
    kinds = []
    for stream in (events, errors):
        stream.flush()
        stream.seek(0)
    for line in events:
        try:
            kinds.append(str(json.loads(line).get("type")))
        except (ValueError, TypeError, AttributeError):
            continue
    tail = [line.decode("utf-8", "replace").strip()[:240] for line in errors.readlines()[-limit:]]
    tail = [line for line in tail if line]
    return f"eventos={kinds or 'ninguno'}; registro={' | '.join(tail) or 'vacío'}"


class CodexCLIBackend(LLMBackend):
    # Proveedor propio con el mismo inicio de sesión de ChatGPT, pero por HTTP/SSE en lugar de websocket.
    HTTP_PROVIDER = "flashback-chatgpt"
    HTTP_BASE_URL = "https://chatgpt.com/backend-api/codex"

    def __init__(self, model, timeout_s=300, context_size=128000, executable="codex", effort="",
                 transport="default", stream_idle_timeout_s=60):
        if transport not in ("default", "http"):
            raise ValueError("transport debe ser default o http")
        if float(stream_idle_timeout_s) <= 0:
            raise ValueError("stream_idle_timeout_s debe ser positivo")
        self.transport, self.stream_idle_timeout_s = transport, float(stream_idle_timeout_s)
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

    def _transport_args(self):
        """Con transport=http, codex habla por SSE y corta las respuestas que se quedan mudas.

        El websocket de ``responses`` puede dejar de recibir tras el primer mensaje sin cerrarse; codex espera
        entonces su propio límite (varios minutos) antes de reintentar. El proveedor integrado de OpenAI no
        admite sobrescrituras, así que se declara uno equivalente con un silencio máximo corto.
        """
        if self.transport != "http":
            return []
        idle_ms = int(self.stream_idle_timeout_s * 1000)
        provider = (f'{{name="ChatGPT HTTP", base_url="{self.HTTP_BASE_URL}", wire_api="responses", '
                    f'requires_openai_auth=true, supports_websockets=false, '
                    f'stream_idle_timeout_ms={idle_ms}, stream_max_retries=2}}')
        return ["-c", f'model_provider="{self.HTTP_PROVIDER}"', "-c", f"model_providers.{self.HTTP_PROVIDER}={provider}"]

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
                       *self._transport_args(),
                       *(["-c", f'model_reasoning_effort="{self.effort}"'] if self.effort else []),
                       "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                       "--output-schema", str(schema_path), "--output-last-message", str(output_path), "--json", "-"]
            start = time.monotonic()
            with tempfile.TemporaryFile(mode="w+b") as prompt_file, tempfile.TemporaryFile(mode="w+b") as events, \
                    tempfile.TemporaryFile(mode="w+b") as errors:
                prompt_file.write(prompt.encode("utf-8"))
                prompt_file.seek(0)
                # El registro de codex se conserva en un temporal para explicar cuelgues y fallos.
                env = {**os.environ, "RUST_LOG": os.environ.get("CODEX_RUST_LOG", "info")}
                process = subprocess.Popen(command, cwd=directory, stdin=prompt_file, stdout=events, stderr=errors,
                                           env=env, start_new_session=True)
                try:
                    while process.poll() is None:
                        if should_cancel():
                            raise Cancelled()
                        if time.monotonic() - start >= self.timeout_s:
                            detail = _diagnostics(events, errors)
                            log.warning("codex exec sin respuesta tras %.0f s: %s", self.timeout_s, detail)
                            raise TimeoutError(f"codex exec agotó el tiempo límite ({detail})"[:1500])
                        time.sleep(0.05)
                    if should_cancel():
                        raise Cancelled()
                    if process.returncode != 0:
                        problems = _error_messages(events)
                        if any("usage limit" in message.lower() for message in problems):
                            raise BackendUnavailable(problems[0], usage_limit_wait(problems[0]))
                        raise RuntimeError(
                            f"codex exec terminó con código {process.returncode}: {'; '.join(problems) or 'sin mensaje'} "
                            f"({_diagnostics(events, errors)})"[:1500])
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
