"""Bucle de un único trabajo con heartbeat y liberación al cancelar."""
import hashlib
import json
import logging
import signal
import threading
import time
from datetime import datetime, timezone

from .backends.base import BackendUnavailable, Cancelled
from .budget import InputTooLarge, check_budget
from .config import Settings, load_profiles
from .core_client import CoreClient, CoreError, CoreStopped
from .handlers import (generate_questions, journal_compact, verify_questions, fix_question, improve_explanation,
                       build_inventory, build_outline, build_refs, build_section,
                       build_integrate, build_fix, verify_notes, verify_flagged,
                       extract_nodes, judge_nodes, verify_nodes, adopt_stub, node_question, link_parents)
from .profiles import JOB_PROFILES, build_backends
from .validate import validate

HANDLERS = {"generate_questions": generate_questions, "journal_compact": journal_compact,
            "verify_questions": verify_questions, "fix_question": fix_question, "improve_explanation": improve_explanation,
            "build_inventory": build_inventory, "build_outline": build_outline, "build_refs": build_refs,
            "build_section": build_section, "build_integrate": build_integrate,
            "build_fix": build_fix, "verify_notes": verify_notes, "verify_flagged": verify_flagged,
            "extract_nodes": extract_nodes, "judge_nodes": judge_nodes, "verify_nodes": verify_nodes,
            "adopt_stub": adopt_stub, "node_question": node_question, "link_parents": link_parents}


class Worker:
    def __init__(self, settings, profiles, backends, core):
        self.settings, self.profiles, self.backends, self.core = settings, profiles, backends, core
        self.shutdown = threading.Event()
        self.paused_until = {}  # perfil -> instante (monotonic) hasta el que su backend pide esperar (cuota agotada)
        if isinstance(core, CoreClient):
            core.shutdown = self.shutdown

    def eligible_profiles(self):
        return sorted(set(self.backends) & {profile for kind, profile in JOB_PROFILES.items() if kind in HANDLERS})

    def concurrency(self, profile):
        return int((self.profiles.get(profile) or {}).get("concurrency", 1))

    def pause_left(self, profile):
        return max(0.0, self.paused_until.get(profile, 0.0) - time.monotonic())

    def run_once(self, profile=None):
        """Reclama y ejecuta un trabajo; devuelve los segundos a esperar antes del siguiente intento."""
        candidates = [p for p in self.eligible_profiles() if profile is None or p == profile]
        if not candidates:
            raise ValueError("No hay perfiles con manejadores")
        active = [p for p in candidates if self.pause_left(p) <= 0]
        if not active:  # todos en pausa por cuota: no se reclama nada
            return max(5, min(self.pause_left(p) for p in candidates))
        types = sorted(k for k, v in JOB_PROFILES.items() if v in active and k in HANDLERS)
        response = self.core.claim(active, types, {"json_schema": True})
        job = response.get("job")
        if job:
            self.process(job)
            return self.pause_left(job["profile"])
        return max(5, min(60, response.get("retry_after_s") or 5))

    def process(self, job):
        job_id, kind = job["job_id"], job["type"]
        logging.info("claim job_id=%s type=%s duration_ms=0 tokens=0", job_id, kind)
        started, start = datetime.now(timezone.utc).isoformat(), time.monotonic()
        stop_heartbeat, cancelled, lease_lost = threading.Event(), threading.Event(), threading.Event()
        lock = threading.Lock()
        progress = {"phase": "preparing", "tokens_generated": 0, "tokens_per_s": 0.0}
        run = {"profile": job["profile"], "backend": "", "model": "", "prompt_id": "", "prompt_version": 0,
               "params": {}, "input_hash": hashlib.sha256(json.dumps(job["input"], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest(),
               "tokens_in": 0, "tokens_out": 0, "duration_ms": 0, "attempt": job["attempt"], "started_at": started}
        cached = [0]  # tokens servidos desde la caché del prompt (solo se registran en el log: el Core no los guarda)

        def is_cancelled():
            return cancelled.is_set() or self.shutdown.is_set() or lease_lost.is_set()

        def heartbeat():
            while not stop_heartbeat.wait(max(0.01, job["heartbeat_interval_s"])):
                try:
                    with lock:
                        current = dict(progress)
                    if self.core.heartbeat(job_id, current).get("cancel_requested"):
                        cancelled.set()
                        return
                except CoreError as exc:
                    if exc.code == "lease_lost":
                        lease_lost.set()
                        return
                    logging.warning("heartbeat_error job_id=%s code=%s", job_id, exc.code)

        def update(count, speed):
            with lock:
                progress.update(phase="generating", tokens_generated=max(0, int(count)), tokens_per_s=max(0.0, float(speed)))

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        outcome = "fallo"
        try:
            if JOB_PROFILES.get(kind) != job["profile"] or job["profile"] not in self.backends:
                raise ValueError("Tipo o perfil no admitido")
            profile, backend = self.profiles[job["profile"]], self.backends[job["profile"]]
            template, messages = HANDLERS[kind].prepare(job["input"])
            params = dict(profile.get("params") or {})
            if kind == "build_section":
                params["temperature"] = 0.1
            enable_thinking = True if kind.startswith("build_") else profile.get("enable_thinking", True)
            run.update(backend=profile.get("backend_config", {}).get("type", profile.get("backend_name", "")),
                       model=profile.get("model", profile.get("backend_config", {}).get("model", "")),
                       prompt_id=template.ID, prompt_version=template.VERSION, params=params)
            for attempt in range(self.settings.validation_retries + 1):
                if is_cancelled():
                    raise Cancelled()
                check_budget(backend, messages, job["output_schema"], self.settings.min_free_tokens)
                if self.settings.persist_prompt_text:
                    run["prompt_text"] = json.dumps(messages, ensure_ascii=False)
                result = backend.chat(messages, job["output_schema"], params, enable_thinking, update, is_cancelled)
                run["tokens_in"] += result.tokens_in
                run["tokens_out"] += result.tokens_out
                cached[0] += result.tokens_cached
                if is_cancelled():
                    raise Cancelled()
                if result.finish_reason == "length":
                    self._fail(job_id, "length", "El modelo agotó el contexto", True, run, start)
                    return
                output, errors = validate(result.text, job["output_schema"])
                if not errors and kind == "verify_flagged":
                    errors = verify_flagged.validate_output(job["input"], output)
                if not errors:
                    with lock:
                        progress["phase"] = "delivering"
                    run["duration_ms"] = int((time.monotonic() - start) * 1000)
                    try:
                        self.core.result(job_id, output, run)
                    except CoreError as exc:
                        if exc.status == 422 and exc.code == "invalid_output":
                            self._fail(job_id, "invalid_output", str(exc.details.get("errors", exc)), False, run, start)
                            return
                        raise
                    outcome = "fin"
                    return
                if attempt == self.settings.validation_retries:
                    self._fail(job_id, "invalid_output", "; ".join(errors), False, run, start)
                    return
                messages = messages + [{"role": "assistant", "content": result.text},
                                       {"role": "user", "content": "Corrige la salida JSON. Errores de validación: " + "; ".join(errors)}]
        except Cancelled:
            if not lease_lost.is_set():
                self.core.release(job_id)
            outcome = "cancelado"
        except BackendUnavailable as exc:
            # Cuota agotada u otro bloqueo temporal: el trabajo vuelve a la cola sin gastar intentos y se espera.
            if not lease_lost.is_set():
                self.core.release(job_id)
            self.paused_until[job["profile"]] = max(self.paused_until.get(job["profile"], 0.0), time.monotonic() + exc.retry_after_s)
            logging.warning("backend no disponible, el trabajo %s se devuelve a la cola; espero %s s: %s", job_id, exc.retry_after_s, exc)
            outcome = "en pausa"
        except InputTooLarge as exc:
            self._fail(job_id, "input_too_large", str(exc), False, run, start)
        except CoreError as exc:
            if exc.code != "lease_lost":
                logging.error("core_error job_id=%s code=%s", job_id, exc.code)
        except Exception as exc:
            if is_cancelled():
                if not lease_lost.is_set():
                    self.core.release(job_id)
                outcome = "cancelado"
            else:
                self._fail(job_id, "backend_error", str(exc), True, run, start)
        finally:
            stop_heartbeat.set()
            thread.join(timeout=1)
            logging.info("%s job_id=%s type=%s duration_ms=%s tokens=%s tokens_in=%s cached=%s", outcome, job_id, kind,
                         int((time.monotonic() - start) * 1000), run["tokens_out"], run["tokens_in"], cached[0])

    def _fail(self, job_id, kind, message, retryable, run, start):
        run["duration_ms"] = int((time.monotonic() - start) * 1000)
        self.core.fail(job_id, kind, message, retryable, run)

    def _slot(self, profile):
        """Una plaza: reclama y ejecuta trabajos de su perfil, uno tras otro, hasta que se pare el Worker."""
        while not self.shutdown.is_set():
            try:
                delay = self.run_once(profile)
            except CoreStopped:
                break
            except Exception:
                logging.exception("fallo en la plaza del perfil %s; se reintenta", profile)
                delay = 10
            if delay:
                self.shutdown.wait(delay)

    def run(self):
        slots = []
        for profile in self.eligible_profiles():
            for number in range(self.concurrency(profile)):
                thread = threading.Thread(target=self._slot, args=(profile,), name=f"{profile}-{number + 1}", daemon=True)
                thread.start()
                slots.append(thread)
            logging.info("perfil %s: %s trabajo(s) a la vez", profile, self.concurrency(profile))
        while any(thread.is_alive() for thread in slots) and not self.shutdown.wait(1):
            pass
        for thread in slots:
            thread.join(timeout=5)


def main():
    settings = Settings.from_env()
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(message)s")
    if not settings.worker_token:
        raise ValueError("WORKER_TOKEN es obligatorio")
    profiles = load_profiles(settings)
    backends = build_backends(profiles)
    for name, backend in backends.items():
        logging.info("backend profile=%s healthy=%s", name, backend.health())
    worker = Worker(settings, profiles, backends, CoreClient(settings.core_url, settings.worker_token, settings.worker_id))
    def terminate(signum, frame):
        worker.shutdown.set()
    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGINT, terminate)
    worker.run()


if __name__ == "__main__":
    main()
