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
        # El aviso trunca al minuto y Codex tarda en levantar el límite: si la hora citada pasó hace poco, se reintenta enseguida;
        # darla por «mañana» dejaba el perfil 12 h en pausa con la cuota ya disponible.
        if now - target <= timedelta(minutes=15):
            return 60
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


class RunawayOutput(RuntimeError):
    """El modelo no cierra la respuesta: escribe espacios sin fin dentro del JSON."""


class StreamWatch:
    """Vigila el texto que codex va emitiendo, leído del registro SSE (`transport: http`, nivel trace).

    Con salida estructurada el modelo a veces escribe bien el JSON y luego emite espacios y tabuladores sin
    parar en lugar de la coma siguiente (observado en ~15 % de las generaciones): el esquema no puede prohibir
    el espacio en blanco entre elementos. Una salida normal no tiene tantos blancos seguidos.
    """

    MARKER = "SSE event: "

    def __init__(self, whitespace_limit=200):
        self.limit = whitespace_limit
        self.deltas = 0
        self.blank_run = 0
        self.tail = ""
        self._partial = b""

    def feed(self, data):
        self._partial += data
        *lines, self._partial = self._partial.split(b"\n")
        for raw in lines:
            line = raw.decode("utf-8", "replace")
            if self.MARKER not in line:
                continue
            try:
                event = json.loads(line.split(self.MARKER, 1)[1])
            except ValueError:
                continue
            if event.get("type") != "response.output_text.delta":
                continue
            text = str(event.get("delta") or "")
            self.deltas += 1
            for char in text:
                self.blank_run = self.blank_run + 1 if char.isspace() else 0
            self.tail = (self.tail + text)[-80:]

    def verdict(self):
        if self.limit and self.blank_run >= self.limit:
            return f"{self.blank_run} espacios en blanco seguidos"
        return None

    def summary(self):
        return f"{self.deltas} fragmentos; última salida: {self.tail!r}"


def _diagnostics(events, errors, limit=12, watch=None):
    """Resume qué había hecho codex: tipos de eventos JSON, última salida y últimas líneas de su registro."""
    kinds = []
    for stream in (events, errors):
        stream.flush()
        stream.seek(0)
    for line in events:
        try:
            kinds.append(str(json.loads(line).get("type")))
        except (ValueError, TypeError, AttributeError):
            continue
    lines = [line for line in errors.readlines() if StreamWatch.MARKER not in line.decode("utf-8", "replace")]
    tail = [line.decode("utf-8", "replace").strip()[:240] for line in lines[-limit:]]
    tail = [line for line in tail if line]
    return (f"eventos={kinds or 'ninguno'}; {watch.summary() + '; ' if watch is not None else ''}"
            f"registro={' | '.join(tail) or 'vacío'}")


def cacheable_schema(schema):
    """Esquema que se entrega a Codex: sin los identificadores propios de cada trabajo.

    Codex inserta el esquema de salida antes del contenido del mensaje, así que un esquema distinto en cada llamada impide reutilizar la caché del prompt
    (los ~12k tokens fijos). `fix_question`, `node_question`, `link_parents` y `adopt_stub` llevan en el esquema la lista de ids del lote
    (`enum`) y el tamaño del lote (`maxItems`), de modo que cada trabajo es único: se midió 0-1 % de tokens cacheados frente a 68-80 % en los
    trabajos con esquema fijo. Aquí los `enum` de identificadores pasan a «cadena no vacía» y se quita el `maxItems` de los arrays que los
    contienen. El Worker sigue validando la salida con el esquema exacto del trabajo (los ids siguen siendo obligatorios y se comprueban allí).
    """
    def has_ids(node):
        if isinstance(node, dict):
            values = node.get("enum")
            if isinstance(values, list) and values and all(isinstance(v, str) for v in values) and any(len(v) >= 16 for v in values):
                return True
            return any(has_ids(v) for v in node.values())
        return isinstance(node, list) and any(has_ids(v) for v in node)

    def convert(node):
        if isinstance(node, list):
            return [convert(v) for v in node]
        if not isinstance(node, dict):
            return node
        if has_ids({"enum": node.get("enum")}):
            return {"type": "string", "minLength": 1}
        result = {k: convert(v) for k, v in node.items()}
        if result.get("type") == "array" and "items" in node and has_ids(node["items"]):
            result.pop("maxItems", None)
        return result
    return convert(schema)


class CodexCLIBackend(LLMBackend):
    # Proveedor propio con el mismo inicio de sesión de ChatGPT, pero por HTTP/SSE en lugar de websocket.
    HTTP_PROVIDER = "flashback-chatgpt"
    HTTP_BASE_URL = "https://chatgpt.com/backend-api/codex"

    def __init__(self, model, timeout_s=300, context_size=128000, executable="codex", effort="",
                 transport="default", stream_idle_timeout_s=60, runaway_whitespace=200, runaway_retries=2, workdir=""):
        if int(runaway_whitespace) < 0 or int(runaway_retries) < 0:
            raise ValueError("runaway_whitespace y runaway_retries no pueden ser negativos")
        self.runaway_whitespace, self.runaway_retries = int(runaway_whitespace), int(runaway_retries)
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
        # Directorio de trabajo de codex. Con uno fijo el contexto inicial del prompt es idéntico entre llamadas y el servidor sirve
        # desde su caché casi todo el prefijo fijo (≈ 12k tokens, mucho más baratos en cuota). `random` crea uno nuevo por llamada.
        self.workdir = str(workdir or "")
        if self.workdir != "random" and not self.workdir:
            self.workdir = str(Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "flashback" / "codex-cwd")

    def _working_directory(self, fallback):
        """Directorio fijo (vacío, creado si falta) o el temporal de la llamada si workdir=random."""
        if self.workdir == "random":
            return fallback
        Path(self.workdir).mkdir(parents=True, exist_ok=True)
        return self.workdir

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
        """Ejecuta codex; si la salida se desboca (espacios sin fin) aborta pronto y repite sin gastar un intento del Core."""
        last = None
        for attempt in range(self.runaway_retries + 1):
            try:
                return self._attempt(messages, schema, on_progress, should_cancel)
            except RunawayOutput as exc:
                last = exc
                log.warning("codex: %s (intento %d de %d)", exc, attempt + 1, self.runaway_retries + 1)
                if should_cancel():
                    raise Cancelled()
        raise last

    def _attempt(self, messages, schema, on_progress, should_cancel):
        if should_cancel():
            raise Cancelled()
        with tempfile.TemporaryDirectory(prefix="flashback-codex-") as directory:
            root = Path(directory)
            schema_path, output_path = root / "schema.json", root / "result.json"
            schema_path.write_text(json.dumps(cacheable_schema(schema), ensure_ascii=False), encoding="utf-8")
            prompt = "\n\n".join(f"[{message['role']}]\n{message['content']}" for message in messages)
            command = [self.executable, "-a", "never", "exec", "--sandbox", "read-only", "--model", self.model,
                       *self._transport_args(),
                       *(["-c", f'model_reasoning_effort="{self.effort}"'] if self.effort else []),
                       "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                       "--output-schema", str(schema_path), "--output-last-message", str(output_path), "--json", "-"]
            start = time.monotonic()
            errors_path = root / "stderr.log"
            watch = StreamWatch(self.runaway_whitespace) if self.runaway_whitespace and self.transport == "http" else None
            # El hijo escribe en `errors`; `reader` es otro descriptor con su propio desplazamiento para leer a la vez.
            with tempfile.TemporaryFile(mode="w+b") as prompt_file, tempfile.TemporaryFile(mode="w+b") as events, \
                    open(errors_path, "wb") as errors, open(errors_path, "rb") as reader:
                prompt_file.write(prompt.encode("utf-8"))
                prompt_file.seek(0)
                # El registro de codex se conserva en un temporal para explicar cuelgues y fallos.
                default_log = "info,codex_api::sse::responses=trace" if watch is not None else "info"
                env = {**os.environ, "RUST_LOG": os.environ.get("CODEX_RUST_LOG", default_log)}
                process = subprocess.Popen(command, cwd=self._working_directory(directory), stdin=prompt_file, stdout=events, stderr=errors,
                                           env=env, start_new_session=True)
                last_check = 0.0
                try:
                    while process.poll() is None:
                        if should_cancel():
                            raise Cancelled()
                        if watch is not None and time.monotonic() - last_check >= 0.3:
                            last_check = time.monotonic()
                            watch.feed(reader.read())
                            if watch.verdict():
                                raise RunawayOutput(f"salida desbocada: {watch.verdict()}; {watch.summary()}"[:1500])
                        if time.monotonic() - start >= self.timeout_s:
                            detail = _diagnostics(events, reader, watch=watch)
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
                            f"({_diagnostics(events, reader, watch=watch)})"[:1500])
                    try:
                        result = output_path.read_text(encoding="utf-8")
                        parsed = json.loads(result)
                        Draft202012Validator(schema).validate(parsed)
                    except (OSError, ValueError, UnicodeError, ValidationError) as exc:
                        raise RuntimeError("codex exec devolvió una salida JSON inválida") from exc
                    events.seek(0)
                    tokens_in = tokens_out = tokens_cached = tokens_reasoning = 0
                    for line in events:
                        try:
                            event = json.loads(line)
                            if event.get("type") == "turn.completed":
                                usage = event.get("usage") or {}
                                tokens_in = int(usage.get("input_tokens") or 0)
                                tokens_out = int(usage.get("output_tokens") or 0)
                                tokens_cached = int(usage.get("cached_input_tokens") or 0)
                                tokens_reasoning = int(usage.get("reasoning_output_tokens") or 0)
                        except (ValueError, TypeError, AttributeError):
                            continue
                    on_progress(tokens_out, tokens_out / max(time.monotonic() - start, 0.001))
                    return ChatResult(result, "stop", tokens_in, tokens_out, tokens_cached, tokens_reasoning)
                finally:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
