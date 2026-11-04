"""Operaciones C1, con reintentos de red y errores estructurados."""
import logging
import time

import httpx


class CoreStopped(Exception):
    pass


class CoreError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details or {}


class CoreClient:
    def __init__(self, base_url, token, worker_id, client=None, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.worker_id = worker_id
        self.client = client or httpx.Client(timeout=30.0)
        self.sleep = sleep
        self.shutdown = None

    def _post(self, path, body):
        delay = 1
        while True:
            try:
                response = self.client.post(self.base_url + path, json={"worker_id": self.worker_id, **body},
                                            headers={"X-Device-Token": self.token})
                if response.status_code >= 500 or response.status_code in (408, 429):
                    response.raise_for_status()
                if not response.is_success:
                    try:
                        error = response.json().get("error", {})
                    except ValueError:
                        error = {}
                    raise CoreError(response.status_code, error.get("code", "http_error"),
                                    error.get("message", response.text), error.get("details"))
                return response.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                logging.warning("core_retry path=%s delay=%s error=%s", path, delay, type(exc).__name__)
                if path == "/jobs/claim" and self.shutdown is not None:
                    if self.shutdown.wait(delay):
                        raise CoreStopped() from exc
                else:
                    self.sleep(delay)
                delay = min(delay * 2, 30)

    def claim(self, profiles, job_types, capabilities):
        return self._post("/jobs/claim", {"profiles": profiles, "job_types": job_types, "capabilities": capabilities})

    def heartbeat(self, job_id, progress):
        return self._post(f"/jobs/{job_id}/heartbeat", {"progress": progress})

    def result(self, job_id, output, run):
        return self._post(f"/jobs/{job_id}/result", {"output": output, "run": run})

    def fail(self, job_id, error_kind, message, retryable, run):
        return self._post(f"/jobs/{job_id}/fail", {"error_kind": error_kind, "message": message[:4000], "retryable": retryable, "run": run})

    def release(self, job_id):
        return self._post(f"/jobs/{job_id}/release", {})
