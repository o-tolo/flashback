"""Réplica parcial con snapshots históricos y cursores firmados."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..mobile_dto import SyncPage, SyncRecord
from ..models import SyncMeta
from ..scheduler.fsrs import DEFAULT_WEIGHTS
from .mcq import is_valid_mcq
from .planning import daily_usage
from .questions import review_state_is_valid

PROTOCOL_VERSION = 1


def parameters(settings, scheduler):
    return {"scheduler_version": scheduler.version, "weights": list(getattr(scheduler, "w", DEFAULT_WEIGHTS)),
            "desired_retention": 0.9, "user_timezone": settings.user_timezone,
            "new_questions_per_day": settings.new_questions_per_day,
            "daily_question_budget": settings.daily_question_budget,
            "daily_review_goal": settings.daily_review_goal,
            "distractors_shown": settings.distractors_shown,
            "selection_version": "weighted-finish-v1", "offline_rescheduling": False}


def _fingerprint(params):
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


def _encode(meta, config, kind, after, watermark=None):
    data = {"v": PROTOCOL_VERSION, "epoch": meta.epoch, "config": config,
            "kind": kind, "after": after, "watermark": watermark}
    body = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def _decode(cursor, meta, config, kind, maximum):
    try:
        body, signature = cursor.split(".")
        if not hmac.compare_digest(signature, hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if data["v"] != PROTOCOL_VERSION or data["epoch"] != meta.epoch or data["config"] != config:
            raise HTTPException(410, {"code": "cursor_obsolete", "bootstrap_required": True})
        if data["kind"] != kind or type(data["after"]) is not int or not 0 <= data["after"] <= maximum:
            raise ValueError()
        if kind == "bootstrap" and (type(data["watermark"]) is not int or not data["after"] <= data["watermark"] <= maximum):
            raise ValueError()
        return data
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError) as exc:
        raise HTTPException(400, {"code": "invalid_cursor", "bootstrap_required": True}) from exc


def _utc(value):
    if value is None:
        return None
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    return instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)


def project_record(row, settings: Settings) -> SyncRecord:
    data = row["payload"]
    if isinstance(data, str):
        data = json.loads(data)
    deleted = row["operation"] == "delete" or data is None
    if not deleted and row["entity"] == "question":
        deleted = (data["status"] != "active" or data["type"] != "mcq" or not review_state_is_valid(data["state"])
                   or not is_valid_mcq(data["payload"], settings))
        if not deleted:
            data["state"]["due"] = _utc(data["state"]["due"])
            data["state"]["last_review"] = _utc(data["state"]["last_review"])
    elif not deleted:
        for key in ("created_at", "updated_at"):
            data[key] = _utc(data[key])
    return SyncRecord(entity=row["entity"], id=row["entity_id"], revision=row["seq"],
                      deleted=deleted, data=None if deleted else data)


def read_page(session: Session, settings: Settings, scheduler, kind: str,
              cursor: str | None, limit: int) -> SyncPage:
    # BEGIN explícito: en sqlite3 legacy, un SELECT aislado no fija snapshot.
    session.execute(text("BEGIN"))
    meta = session.get(SyncMeta, 1)
    params = parameters(settings, scheduler)
    config = _fingerprint(params)
    maximum = session.execute(text("SELECT COALESCE(MAX(seq),0) FROM sync_changes")).scalar_one()
    if cursor is None:
        if kind == "changes":
            raise HTTPException(400, {"code": "cursor_required", "bootstrap_required": True})
        after, watermark = 0, maximum
    else:
        decoded = _decode(cursor, meta, config, kind, maximum)
        after, watermark = decoded["after"], decoded["watermark"] if kind == "bootstrap" else maximum
    latest = """AND NOT EXISTS (SELECT 1 FROM sync_changes newer
        WHERE newer.entity=c.entity AND newer.entity_id=c.entity_id
        AND newer.seq>c.seq AND newer.seq<=:watermark)""" if kind == "bootstrap" else ""
    rows = session.execute(text(f"""SELECT c.* FROM sync_changes c WHERE c.seq>:after
        AND c.seq<=:watermark {latest} ORDER BY c.seq LIMIT :limit"""),
        {"after": after, "watermark": watermark, "limit": limit + 1}).mappings().all()
    has_more = len(rows) > limit
    selected = rows[:limit]
    position = selected[-1]["seq"] if has_more else watermark
    records = [project_record(row, settings) for row in selected]
    if kind == "bootstrap":
        records = [record for record in records if not record.deleted]
    generated_at = datetime.now(timezone.utc)
    day, reviews, new = daily_usage(session, settings, generated_at)
    return SyncPage(records=records, next_cursor=_encode(meta, config, kind, position, watermark if kind == "bootstrap" else None),
                    has_more=has_more, changes_cursor=_encode(meta, config, "changes", watermark) if not has_more else None,
                    parameters=params, generated_at=generated_at,
                    daily_usage={"local_date": day, "reviews_today": reviews, "new_answered_today": new,
                                 "daily_budget_remaining": max(0, settings.daily_question_budget - reviews),
                                 "new_budget_remaining": max(0, settings.new_questions_per_day - new)})
