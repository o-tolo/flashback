"""Operaciones locales del Core: python -m flashback_core.cli."""

import argparse
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import sqlite_vec
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text, update

from .config import Settings
from .db import make_engine, make_session_factory, create_vec_tables
from .models import DocumentChunk, EmbeddingState, Node, Question, QuestionState, ReviewLog, SourceUnit
from .scheduler.fsrs import FSRSScheduler
from .security import ROLES, load_devices, mask_token
from .services.backup import backup_db, backup_status, dump_questions
from .services.replay import apply_progress


def alembic_config(settings):
    root = Path(__file__).resolve().parents[1]
    if not (root / "alembic.ini").exists():
        root = Path(sys.prefix) / "share" / "flashback-core"
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    config.attributes["settings"] = settings
    return config


def migrate(settings):
    command.upgrade(alembic_config(settings), "head")


def embed_pending(settings, embedder=None, out=print) -> int:
    """Vectoriza en lotes pequeños los fragmentos y las preguntas pendientes; una escritura corta por lote. 0 si no queda nada."""
    from .services.embeddings import EmbeddingClient
    from .services.pending_embeddings import retry_chunks, retry_questions
    embedder = embedder or EmbeddingClient(settings)
    engine = make_engine(settings)
    factory = make_session_factory(engine)
    done = 0
    try:
        while True:
            with factory() as session:
                stats = retry_chunks(session, settings, embedder, settings.embedding_batch)
                session.commit()
            done += stats["embedded"]
            if stats["pending"]:
                out(f"El servicio de embeddings no responde: quedan {stats['pending']} fragmentos sin vector ({done} hechos). Reintenta con `reindex-embeddings --embed`.")
                return 1
            if not stats["embedded"]:
                break
            out(f"{done} fragmentos vectorizados")
        embedded_questions = 0
        while True:
            with factory() as session:
                questions = retry_questions(session, settings, embedder, settings.embedding_retry_batch)
                session.commit()
            if questions["pending"]:
                out(f"El servicio de embeddings no responde: quedan {questions['pending']} preguntas sin vector.")
                return 1
            if not questions["embedded"]:
                break
            embedded_questions += questions["embedded"]
        out(f"Listo: {done} fragmentos y {embedded_questions} preguntas vectorizados.")
        return 0
    finally:
        engine.dispose()


def reindex(settings):
    engine = make_engine(settings)
    try:
        with engine.begin() as conn:
            for name in ("vec_chunks", "vec_questions", "vec_units", "vec_nodes"):
                conn.exec_driver_sql(f"DROP TABLE IF EXISTS {name}")
            create_vec_tables(conn, settings.embedding_dim)
            conn.execute(update(DocumentChunk).values(embedded_at=None))
            conn.execute(update(Question).values(embedded_at=None))
            conn.execute(update(SourceUnit).values(embedded_at=None))
            conn.execute(update(Node).values(embedded_at=None))
            conn.execute(text("DELETE FROM embedding_state"))
            conn.execute(EmbeddingState.__table__.insert().values(id=1, model=settings.embedding_model, dim=settings.embedding_dim))
    finally:
        engine.dispose()


def restore(settings, source, reviews=None, force=False):
    source = Path(source).resolve(strict=True)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    destination = settings.db_path
    if destination.exists() and not force:
        raise ValueError("Ya existe flashback.db; usa --force con el Core detenido")
    # Preparamos y verificamos una copia provisional antes de sustituir datos.
    temp = settings.data_dir / (".restore-" + secrets.token_hex(8) + ".sqlite")
    engine = None
    try:
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(temp) as dst:
            src.backup(dst)
            dst.enable_load_extension(True)
            sqlite_vec.load(dst)
            dst.enable_load_extension(False)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("La copia no supera integrity_check")
        from sqlalchemy import create_engine, event
        engine = create_engine(f"sqlite:///{temp}")
        @event.listens_for(engine, "connect")
        def load_vec(conn, _):
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            conn.execute("PRAGMA foreign_keys=ON")
        if reviews:
            with Session_for_restore(engine) as session:
                affected = set()
                with Path(reviews).open(encoding="utf-8") as file:
                    for line in file:
                        if not line.strip():
                            continue
                        item = json.loads(line)
                        if session.get(ReviewLog, item["id"]):
                            continue
                        for key in ("reviewed_at", "received_at"):
                            item[key] = datetime.fromisoformat(item[key].replace("Z", "+00:00")).replace(tzinfo=None)
                        session.add(ReviewLog(**{key: item[key] for key in ("id", "question_id", "rating", "correct", "elapsed_ms", "reviewed_at", "received_at", "scheduler_version")}))
                        session.flush()
                        affected.add(item["question_id"])
                for question_id in affected:
                    state = session.get(QuestionState, question_id)
                    if state is None:
                        raise ValueError(f"No existe el estado de {question_id}")
                    apply_progress(session, state, FSRSScheduler())
                session.commit()
        engine.dispose()
        engine = None
        with sqlite3.connect(temp) as conn:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("La restauración no supera integrity_check")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if destination.exists():
            archive = settings.data_dir / "archive"
            archive.mkdir(exist_ok=True)
            label = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
            for suffix in ("", "-wal", "-shm"):
                old = Path(str(destination) + suffix)
                if old.exists():
                    shutil.move(str(old), str(archive / (f"flashback-{label}.db" + suffix)))
        os.replace(temp, destination)
    finally:
        if engine:
            engine.dispose()
        temp.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(str(temp) + suffix).unlink(missing_ok=True)


def graph_command(settings, args):
    """Operaciones del grafo de conocimiento (docs/GRAFO.md): extraer, avanzar, estadísticas y vaciar preguntas."""
    from sqlalchemy import select as sa_select
    from .models import Course
    from .services import nodes as graph
    from .services.embeddings import EmbeddingClient
    engine = make_engine(settings)
    try:
        with make_session_factory(engine)() as session:
            if args.graph_action == "extract":
                course = session.scalar(sa_select(Course).where(Course.slug == args.course))
                if course is None:
                    raise ValueError(f"No existe el curso {args.course}")
                jobs = graph.enqueue_course_extraction(session, course.id, settings, args.limit, args.force, args.heading)
                session.commit()
                print(f"{len(jobs)} trabajos extract_nodes encolados")
            elif args.graph_action == "advance":
                print(graph.advance_candidates(session, settings, EmbeddingClient(settings)))
                from .services.verification import flush_waiting_questions
                print({"question_jobs": graph.enqueue_missing_questions(session, settings),
                       "verify_jobs": flush_waiting_questions(session, settings)})
                from .services.links import maybe_consolidate
                print(maybe_consolidate(session, settings))
                session.commit()
            elif args.graph_action == "refresh":
                from .services.prerequisites import refresh
                print({"updated_questions": refresh(session)})
                session.commit()
            elif args.graph_action == "stats":
                from .services.graph_health import graph_stats
                print(json.dumps(graph_stats(session), ensure_ascii=False, indent=2, default=str))
            elif args.graph_action == "reset-questions":
                if not args.yes:
                    raise ValueError("Borra las preguntas (todas, o las de --course), su estado y su historial. Haz antes `flashback-core backup` y repite con --yes")
                course_id = None
                if args.course:
                    course = session.scalar(sa_select(Course).where(Course.slug == args.course))
                    if course is None:
                        raise ValueError(f"No existe el curso {args.course}")
                    course_id = course.id
                print(f"{graph.reset_questions(session, course_id)} preguntas borradas" + (f" de {args.course}" if args.course else " (todas las asignaturas)"))
                session.commit()
    finally:
        engine.dispose()


def Session_for_restore(engine):
    from sqlalchemy.orm import Session
    return Session(engine)


def doctor(settings):
    failed = False
    def report(label, status, detail=""):
        nonlocal failed
        print(f"{status} {label}" + (f": {detail}" if detail else ""))
        failed |= status == "✗"
    report("Python ≥ 3.12", "✓" if sys.version_info >= (3, 12) else "✗", sys.version.split()[0])
    try:
        with sqlite3.connect(":memory:") as conn:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            report("sqlite-vec", "✓", conn.execute("select vec_version()").fetchone()[0])
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(content)")
            report("FTS5", "✓")
    except Exception as exc:
        report("sqlite-vec / FTS5", "✗", str(exc))
    try:
        if not settings.data_dir.is_dir():
            raise FileNotFoundError(settings.data_dir)
        import tempfile
        with tempfile.TemporaryFile(dir=settings.data_dir):
            free = shutil.disk_usage(settings.data_dir).free
        report("DATA_DIR escribible", "✓" if free else "✗", f"{free} bytes libres")
    except OSError as exc:
        report("DATA_DIR", "✗", str(exc))
    try:
        devices = load_devices(settings.devices_path)
        report("Dispositivo admin", "✓" if "admin" in devices.values() else "✗")
    except Exception:
        report("Dispositivos", "✗", "no se pudo leer o validar devices.conf")
    try:
        with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as conn:
            current = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        head = ScriptDirectory.from_config(alembic_config(settings)).get_current_head()
        report("Migraciones", "✓" if current == head else "✗", f"{current} / {head}")
        engine = make_engine(settings)
        try:
            with make_session_factory(engine)() as session:
                statuses = backup_status(session, settings)
                for kind, value in statuses.items():
                    report(f"Copia {kind}", "⚠" if value["stale"] else "✓", "no existe" if value["age_hours"] is None else f"{value['age_hours']:.1f} h")
        finally:
            engine.dispose()
    except Exception as exc:
        report("Migraciones / copias", "✗", str(exc))
    for label, url in (("Embeddings", settings.embedding_base_url), ("LLM", os.environ.get("LLM_BASE_URL"))):
        if not url:
            continue
        try:
            with urlopen(url.rstrip("/") + ("/health" if label == "LLM" else "/"), timeout=2) as response:
                report(label, "✓", str(response.status))
        except HTTPError as exc:  # contestó: el servicio está arriba aunque no tenga esa ruta (el de embeddings solo expone /health y /v1/embeddings)
            report(label, "✓", f"responde (HTTP {exc.code})")
        except Exception as exc:
            report(label, "⚠", str(exc))
    if shutil.which("tailscale"):
        try:
            result = subprocess.run(["tailscale", "status"], capture_output=True, text=True, timeout=5)
            report("Tailscale", "✓" if result.returncode == 0 else "⚠", result.stdout.strip() or result.stderr.strip())
        except (OSError, subprocess.TimeoutExpired) as exc:
            report("Tailscale", "⚠", str(exc))
    return int(failed)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="flashback-core")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("doctor", "migrate", "backup", "reindex-embeddings"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--data-dir", type=Path)
        if name == "reindex-embeddings":
            cmd.add_argument("--embed", action="store_true",
                             help="después de vaciar los vectores, vectoriza fragmentos y preguntas en lotes pequeños (necesita el servidor de embeddings)")
    cmd = sub.add_parser("restore")
    cmd.add_argument("--db", required=True, type=Path)
    cmd.add_argument("--reviews", type=Path)
    cmd.add_argument("--data-dir", type=Path)
    cmd.add_argument("--force", action="store_true")
    graph = sub.add_parser("graph")
    graph_sub = graph.add_subparsers(dest="graph_action", required=True)
    extract = graph_sub.add_parser("extract")
    extract.add_argument("--course", required=True)
    extract.add_argument("--limit", type=int)
    extract.add_argument("--heading", help="solo los chunks cuyo encabezado contiene este texto (p. ej. «Capítulo 3»)")
    extract.add_argument("--force", action="store_true")
    extract.add_argument("--data-dir", type=Path)
    for name in ("advance", "stats", "refresh"):
        graph_sub.add_parser(name).add_argument("--data-dir", type=Path)
    reset = graph_sub.add_parser("reset-questions")
    reset.add_argument("--yes", action="store_true")
    reset.add_argument("--course", help="borra solo las preguntas de esta asignatura; sin él se borran las de todas")
    reset.add_argument("--data-dir", type=Path)
    devices = sub.add_parser("devices")
    device_sub = devices.add_subparsers(dest="device_action", required=True)
    add = device_sub.add_parser("add")
    add.add_argument("role", choices=ROLES)
    add.add_argument("--name", default="")
    add.add_argument("--data-dir", type=Path)
    listing = device_sub.add_parser("list")
    listing.add_argument("--data-dir", type=Path)
    args = parser.parse_args(argv)
    settings = Settings(**({"data_dir": args.data_dir} if args.data_dir else {}))
    try:
        if args.action == "doctor":
            return doctor(settings)
        if args.action == "migrate":
            migrate(settings)
        elif args.action == "backup":
            db_copy = backup_db(settings)
            questions_copy = dump_questions(settings, force=True)
            if not db_copy or not questions_copy:
                return 1
        elif args.action == "restore":
            restore(settings, args.db, args.reviews, args.force)
        elif args.action == "reindex-embeddings":
            reindex(settings)
            if args.embed:
                return embed_pending(settings)
        elif args.action == "graph":
            graph_command(settings, args)
        elif args.action == "devices":
            if args.device_action == "add":
                settings.data_dir.mkdir(parents=True, exist_ok=True)
                token = secrets.token_urlsafe(48)
                name = args.name.replace("\n", " ").replace("\r", " ")
                load_devices(settings.devices_path)
                fd = os.open(settings.devices_path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
                with os.fdopen(fd, "a+") as file:
                    file.seek(0, os.SEEK_END)
                    if file.tell():
                        file.seek(file.tell() - 1)
                        if file.read(1) != "\n":
                            file.write("\n")
                    if name:
                        file.write(f"# {name}\n")
                    file.write(f"{token} {args.role}\n")
                print(token)
            else:
                for token, role in load_devices(settings.devices_path).items():
                    print(f"{mask_token(token)} {role}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
