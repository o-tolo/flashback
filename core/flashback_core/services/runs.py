"""generation_runs: trazabilidad de cada ejecución de un trabajo (N10)."""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import GenerationRun, Job, utcnow


def record_run(session: Session, job: Job, run: dict | None, outcome: str, settings: Settings,
               error: str | None = None) -> GenerationRun:
    run = run or {}

    def num(key: str) -> int:
        value = run.get(key, 0)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    def text(key: str) -> str:
        value = run.get(key, "")
        return value if isinstance(value, str) else ""

    params = run.get("params")
    prompt = run.get("prompt_text")
    row = GenerationRun(
        job_id=job.id, kind=job.type, profile=text("profile") or job.profile, backend=text("backend"),
        model=text("model"), prompt_id=text("prompt_id"), prompt_version=num("prompt_version"),
        params=params if isinstance(params, dict) else {}, input_hash=text("input_hash"),
        tokens_in=num("tokens_in"), tokens_out=num("tokens_out"), duration_ms=num("duration_ms"),
        attempt=num("attempt") or job.attempts, outcome=outcome, error=error,
        prompt_text=prompt if settings.persist_prompt_text and isinstance(prompt, str) else None,
        started_at=_parse(run.get("started_at")), finished_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def _parse(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is None else parsed.astimezone(timezone.utc).replace(tzinfo=None)
