"""Copias locales coherentes y registros de recuperación."""

import json
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..models import BackupRun, Question, utcnow

log = logging.getLogger(__name__)
_guard = threading.Lock()
_locks = {}
_dirty = set()
QUESTION_FIELDS = ("id", "course_id", "chunk_id", "source_document_id", "type", "payload", "status",
                   "payload_version", "replaces_id", "flag_rejections", "origin", "run_id", "created_at", "updated_at")
REVIEW_FIELDS = ("id", "question_id", "rating", "correct", "elapsed_ms", "reviewed_at", "received_at", "scheduler_version")


def _key(settings):
    return str(settings.data_dir.resolve())


def _lock(settings, kind):
    with _guard:
        return _locks.setdefault((_key(settings), kind), threading.RLock())


def _json(value):
    if isinstance(value, datetime):
        return value.isoformat() + ("Z" if value.tzinfo is None else "")
    raise TypeError(type(value).__name__)


def _path(settings, kind):
    return settings.data_dir / "backups" / kind


def _record(settings, kind, path, error=None):
    try:
        if not settings.db_path.exists():
            return
        with sqlite3.connect(settings.db_path, timeout=10) as conn:
            conn.execute("INSERT INTO backup_runs (kind,path,bytes,status,error,created_at) VALUES (?,?,?,?,?,?)",
                         (kind, str(path.relative_to(settings.data_dir)), path.stat().st_size if path.exists() else 0,
                          "error" if error else "ok", str(error) if error else None, utcnow().isoformat(sep=" ")))
    except Exception:
        log.exception("No se pudo registrar la copia %s", kind)


def _rotate(directory, pattern, keep):
    for path in sorted(directory.glob(pattern), reverse=True)[keep:]:
        path.unlink()


def dump_questions(settings, *, force=False):
    key = _key(settings)
    with _lock(settings, "questions"):
        directory = _path(settings, "questions")
        path = directory / (datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f") + ".jsonl")
        tmp = path.with_suffix(".tmp")
        try:
            existing = sorted(directory.glob("*.jsonl")) if directory.exists() else []
            if not force and existing and (datetime.now().timestamp() - existing[-1].stat().st_mtime < settings.backup_questions_min_interval_s):
                _dirty.add(key)
                return None
            directory.mkdir(parents=True, exist_ok=True)
            from ..db import make_engine, make_session_factory
            engine = make_engine(settings)
            try:
                with make_session_factory(engine)() as session, tmp.open("w", encoding="utf-8") as output:
                    for question in session.scalars(select(Question).order_by(Question.id)).yield_per(500):
                        data = {name: getattr(question, name) for name in QUESTION_FIELDS}
                        output.write(json.dumps({"format_version": 1, "question": data}, ensure_ascii=False, default=_json) + "\n")
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(tmp, path)
            finally:
                engine.dispose()
            _rotate(directory, "*.jsonl", settings.backup_questions_keep)
            _dirty.discard(key)
            _record(settings, "questions", path)
            return path
        except Exception as exc:
            _dirty.add(key)
            tmp.unlink(missing_ok=True)
            log.exception("No se pudieron copiar las preguntas")
            _record(settings, "questions", path, exc)
            return None


def flush_questions(settings):
    if _key(settings) in _dirty:
        return dump_questions(settings, force=True)
    return None


def install_question_events(factory, settings):
    @event.listens_for(factory, "before_flush")
    def before_flush(session, _context, _instances):
        if any(isinstance(obj, Question) for obj in session.new) or any(
            isinstance(obj, Question) and session.is_modified(obj, include_collections=False)
            for obj in session.dirty
        ):
            session.info["backup_questions_changed"] = True

    @event.listens_for(factory, "after_commit")
    def after_commit(session):
        if not session.in_nested_transaction() and session.info.pop("backup_questions_changed", False):
            _dirty.add(_key(settings))
            dump_questions(settings)

    @event.listens_for(factory, "after_rollback")
    def after_rollback(session):
        if not session.in_nested_transaction():
            session.info.pop("backup_questions_changed", None)


def append_reviews(settings, reviews):
    if not reviews:
        return
    path = _path(settings, "reviews") / "reviews.jsonl"
    with _lock(settings, "reviews"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            seen = set()
            if path.exists():
                with path.open(encoding="utf-8") as source:
                    seen = {json.loads(line)["id"] for line in source if line.strip()}
            with path.open("a", encoding="utf-8") as output:
                for review in reviews:
                    data = {field: getattr(review, field) for field in REVIEW_FIELDS}
                    if data["id"] not in seen:
                        output.write(json.dumps(data, ensure_ascii=False, default=_json) + "\n")
                        seen.add(data["id"])
                output.flush()
                os.fsync(output.fileno())
            _record(settings, "reviews", path)
        except Exception as exc:
            log.exception("No se pudieron copiar los repasos")
            _record(settings, "reviews", path, exc)


## @brief Retira del diario de reviews los repasos de las preguntas indicadas y devuelve las líneas retiradas.
# @details El diario es de solo añadir; este es el único caso en que se reescribe: al eliminar una asignatura sus
# preguntas dejan de existir y `restore` fallaría al reaplicar repasos de preguntas inexistentes.
# @param settings Configuración con DATA_DIR.
# @param question_ids Conjunto de UUID de preguntas eliminadas.
# @return Lista de líneas JSON retiradas, para que el llamador las archive.
def remove_reviews(settings, question_ids):
    path = _path(settings, "reviews") / "reviews.jsonl"
    if not question_ids or not path.exists():
        return []
    with _lock(settings, "reviews"):
        kept, removed = [], []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            (removed if json.loads(line)["question_id"] in question_ids else kept).append(line)
        if removed:
            tmp = path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as output:
                output.write("".join(line + "\n" for line in kept))
                output.flush()
                os.fsync(output.fileno())
            os.replace(tmp, path)
            _record(settings, "reviews", path)
        return removed


def backup_db(settings, *, progress=None):
    with _lock(settings, "db"):
        directory = _path(settings, "db")
        path = directory / (datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f") + ".sqlite")
        tmp = path.with_suffix(".tmp")
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as source, sqlite3.connect(tmp) as dest:
                source.backup(dest, pages=64, progress=progress)
            os.replace(tmp, path)
            _rotate(directory, "*.sqlite", settings.backup_db_keep)
            _record(settings, "db", path)
            return path
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            log.exception("No se pudo copiar la base de datos")
            _record(settings, "db", path, exc)
            return None


def check_db_backup(settings):
    if not settings.db_path.exists():
        return False
    lock = _lock(settings, "db")
    if not lock.acquire(blocking=False):
        return False
    directory = _path(settings, "db")
    try:
        copies = sorted(directory.glob("*.sqlite")) if directory.exists() else []
        if copies and datetime.now().timestamp() - copies[-1].stat().st_mtime <= settings.backup_db_interval_h * 3600:
            lock.release()
            return False
        # El cerrojo debe adquirirse en el hilo que lo libera.
        lock.release()
        with _guard:
            running = (_key(settings), "db-running")
            if running in _locks:
                return False
            _locks[running] = True
        def worker():
            try:
                backup_db(settings)
            finally:
                with _guard:
                    _locks.pop(running, None)
        threading.Thread(target=worker, daemon=True, name="flashback-backup").start()
        return True
    except Exception:
        lock.release()
        log.exception("No se pudo comprobar la copia de la base")
        return False


def backup_status(session: Session, settings):
    result = {}
    for kind in ("db", "questions", "reviews"):
        row = session.scalars(select(BackupRun).where(BackupRun.kind == kind, BackupRun.status == "ok").order_by(BackupRun.created_at.desc(), BackupRun.id.desc()).limit(1)).first()
        age = max(0, (utcnow() - row.created_at).total_seconds() / 3600) if row else None
        result[kind] = {"run": row, "age_hours": age, "stale": age is None or age > settings.backup_stale_warn_h}
    return result
