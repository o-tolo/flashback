"""Pantallas administrativas; las acciones reutilizan los contratos del Core."""

import base64
import hashlib
import hmac
import secrets
import statistics
import time
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import begin_write
from ..deps import get_session
from ..errors import ApiError
from ..models import Course, Document, DocumentChunk, GenerationRun, Job, Question, QuestionFlag, ReviewLog, Tag, Verification
from ..routers import courses, operations, queue
from ..security import load_devices, mask_token
from ..services.generation import generate_more, generation_payload
from ..services.flag_review import force_flag_batch
from ..services.ingest import enqueue_generation, ingest_document
from ..services.course_purge import purge_course
from ..services.journal import estimate_tokens, journal_text
from ..services.paths import course_path
from ..services.graph_health import graph_stats
from ..services.graph_map import graph_map
from ..services.quality import coverage_overview, flag_overview, quality_metrics, review_stats, reviewer_backend
from ..services.stats import overview
from . import labels

class UIRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except (HTTPException, ApiError) as exc:
                return error(request, exc)
        return wrapped


router = APIRouter(prefix="/ui", include_in_schema=False, route_class=UIRoute)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
labels.install(templates.env)
COOKIE = "flashback_ui"
LOGIN_COOKIE = "flashback_login"


def digest(key, value):
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def make_session(token):
    encoded = base64.urlsafe_b64encode(token.encode()).decode()
    value = f"{encoded}.{int(time.time())}"
    return f"{value}.{digest(token, 'session:' + value)}"


def valid_session(request):
    try:
        value, issued, signature = request.cookies.get(COOKIE, "").split(".")
        token = base64.urlsafe_b64decode(value.encode()).decode()
        age = time.time() - int(issued)
        return (0 <= age <= request.app.state.settings.ui_session_hours * 3600
                and hmac.compare_digest(signature, digest(token, f"session:{value}.{issued}"))
                and load_devices(request.app.state.settings.devices_path).get(token) == "admin")
    except (TypeError, ValueError, UnicodeError):
        return False


def csrf_value(cookie):
    return digest(digest(cookie, "flashback-ui-csrf-key"), "formulario")


async def csrf(request: Request):
    cookie = request.cookies.get(COOKIE) if valid_session(request) else request.cookies.get(LOGIN_COOKIE)
    form = await request.form()
    if not cookie or not hmac.compare_digest(str(form.get("csrf", "")).encode("utf-8"), csrf_value(cookie).encode("ascii")):
        raise HTTPException(403, "Token CSRF inválido")
    return form


def system_status(request):
    """Resumen para la cabecera: ¿hay Worker conectado, está abierta la compuerta, cuánto trabajo hay?"""
    try:
        settings = request.app.state.settings
        with request.app.state.session_factory() as session:
            state = queue.queue_state(request, session, settings)
        worker = state["worker"]
        connected = bool(worker and worker["last_contact_s"] < 3 * settings.queue_heartbeat_interval_s)
        waiting = sum(state["counts"].get("pending", {}).values())
        running = sum(state["counts"].get("claimed", {}).values())
        return {"worker": connected, "gate_open": state["gate"]["open"], "mode": state["control"]["mode"],
                "waiting": waiting, "running": running}
    except Exception:  # la cabecera nunca debe romper una pantalla
        return None


def page(request, template, *, status_code=200, **context):
    cookie = request.cookies.get(COOKIE, "")
    status = system_status(request) if template != "login.html" and valid_session(request) else None
    return templates.TemplateResponse(request=request, name=template, context={"csrf": csrf_value(cookie), "status": status, **context}, status_code=status_code)


def redirect(path):
    return RedirectResponse(path, status_code=303)


def error(request, exc, status=400):
    if isinstance(exc, ApiError):
        message, status = exc.message, exc.status
    elif isinstance(exc, HTTPException):
        message, status = exc.detail, exc.status_code
        if isinstance(message, dict):
            message = message.get("message", str(message))
    elif isinstance(exc, ValidationError):
        message = "Revisa los campos introducidos."
    else:
        message = str(exc)
    return page(request, "error.html", message=message, status_code=status)


def course_document(session, document_id):
    document = session.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(404, "Documento no encontrado")
    return document


@router.get("/login")
def login_form(request: Request):
    nonce = secrets.token_urlsafe(32)
    response = templates.TemplateResponse(request=request, name="login.html", context={"csrf": csrf_value(nonce)})
    response.set_cookie(LOGIN_COOKIE, nonce, httponly=True, samesite="strict", secure=request.app.state.settings.ui_cookie_secure, max_age=1800, path="/ui")
    return response


@router.post("/login")
async def login(request: Request, form=Depends(csrf)):
    token = str(form.get("token", ""))
    if load_devices(request.app.state.settings.devices_path).get(token) != "admin":
        return templates.TemplateResponse(request=request, name="login.html", context={"csrf": csrf_value(request.cookies[LOGIN_COOKIE]), "message": "Token de administración inválido."}, status_code=401)
    response = redirect("/ui/")
    settings = request.app.state.settings
    response.set_cookie(COOKIE, make_session(token), httponly=True, samesite="strict", secure=settings.ui_cookie_secure, max_age=settings.ui_session_hours * 3600, path="/ui")
    response.delete_cookie(LOGIN_COOKIE, path="/ui")
    return response


@router.post("/logout")
def logout(form=Depends(csrf)):
    response = redirect("/ui/login")
    response.delete_cookie(COOKIE, path="/ui")
    return response


@router.get("/")
def home(request: Request, session: Session = Depends(get_session)):
    settings = request.app.state.settings
    metrics = {item["id"]: item for item in overview(session, settings)["courses"]}
    rows = []
    for course in session.scalars(select(Course).order_by(Course.name)):
        docs = session.scalars(select(Document).where(Document.course_id == course.id, Document.deleted_at.is_(None))).all()
        data = metrics.get(course.id, {})
        coverage = data.get("coverage", {})
        total = coverage.get("total_chunks", 0)
        covered = coverage.get("covered_chunks", 0)
        active, pending = data.get("active", 0), data.get("pending_verification", 0)
        if not docs:
            step, link = "Sube los apuntes de esta asignatura.", f"/ui/courses/{course.slug}"
        elif not (active or pending):
            step, link = "Genera las primeras preguntas.", "/ui/generation"
        elif pending:
            step, link = f"{pending} preguntas esperan verificación (se hace en la cola).", "/ui/queue"
        elif total and covered < total:
            step, link = f"Faltan preguntas en {total - covered} de {total} fragmentos.", "/ui/generation"
        else:
            step, link = "Lista para estudiar desde la app del móvil.", f"/ui/courses/{course.slug}"
        rows.append({"course": course, "documents": len(docs), "active": active, "pending": pending,
                     "flagged": data.get("flagged", 0), "total": total, "covered": covered, "step": step, "link": link,
                     "lint_errors": sum(1 for d in docs if d.lint_status == "error")})
    from ..services.backup import backup_status
    names = {"db": "base de datos", "questions": "preguntas", "reviews": "historial de repasos"}
    stale = [names.get(kind, kind) for kind, item in backup_status(session, settings).items() if item.get("stale")]
    return page(request, "home.html", rows=rows, stale_backups=stale)


@router.get("/help")
def help_page(request: Request):
    return page(request, "help.html")


def percentage(value):
    return f"{value * 100:.1f} %" if value is not None else "Sin datos"


@router.get("/verification")
def verification(request: Request, session: Session = Depends(get_session)):
    settings = request.app.state.settings
    resolved_at = (select(Verification.target_id, func.max(Verification.created_at).label("resolved_at"))
                   .where(Verification.target_kind == "flag").group_by(Verification.target_id).subquery())
    recent = {}
    for status in ("accepted", "rejected"):
        recent[status] = session.execute(
            select(QuestionFlag, Question, resolved_at.c.resolved_at)
            .join(Question, Question.id == QuestionFlag.question_id)
            .outerjoin(resolved_at, resolved_at.c.target_id == QuestionFlag.id)
            .where(QuestionFlag.status == status, QuestionFlag.kind == "wrong")
            .order_by(func.coalesce(resolved_at.c.resolved_at, QuestionFlag.flagged_at).desc(), QuestionFlag.id.desc())
            .limit(20)
        ).all()
    messages = {"created": "Se ha creado un lote de revisión. Puedes seguirlo en la cola.",
                "empty": "No hay marcas pendientes elegibles para crear un lote."}
    return page(request, "verification.html", flags=flag_overview(session, settings),
                recent=recent, metrics=quality_metrics(session), reviewer=reviewer_backend(session),
                percentage=percentage, message=messages.get(request.query_params.get("result")))


@router.post("/verification/review-now")
def review_flags_now(request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        begin_write(session)
        job = force_flag_batch(session, request.app.state.settings)
        session.commit()
        return redirect("/ui/verification?result=" + ("created" if job else "empty"))
    except (HTTPException, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.get("/stats")
def stats(request: Request, session: Session = Depends(get_session)):
    settings = request.app.state.settings
    return page(request, "stats.html", coverage=coverage_overview(session, settings),
                stats=review_stats(session, settings), percentage=percentage)


@router.get("/graph")
def graph_health(request: Request, session: Session = Depends(get_session)):
    return page(request, "graph.html", stats=graph_stats(session), percentage=percentage)


@router.get("/graph/map")
def graph_map_page(request: Request):
    return page(request, "graph_map.html")


@router.get("/graph/map.json")
def graph_map_data(request: Request, session: Session = Depends(get_session)):
    return JSONResponse(graph_map(session), headers={"Cache-Control": "no-store"})


@router.get("/courses")
def course_list(request: Request, session: Session = Depends(get_session)):
    q = request.query_params
    removed = {"slug": q["deleted"], "questions": q.get("questions", "0"), "documents": q.get("documents", "0")} if q.get("deleted") else None
    return page(request, "courses.html", courses=session.scalars(select(Course).order_by(Course.name)).all(), removed=removed)


@router.post("/courses")
def course_create(request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        body = courses.CourseCreate(slug=str(form.get("slug", "")), name=str(form.get("name", "")), description=str(form.get("description", "")))
        courses.create_course(body, session, request.app.state.settings)
        return redirect(f"/ui/courses/{body.slug}")
    except (HTTPException, ValidationError, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.get("/courses/{slug}")
def course_detail(slug: str, request: Request, session: Session = Depends(get_session)):
    try:
        course = courses._get_course(session, slug)
        metrics = next((x for x in overview(session, request.app.state.settings)["courses"] if x["id"] == course.id), {})
        docs = session.scalars(select(Document).where(Document.course_id == course.id, Document.deleted_at.is_(None))).all()
        purge_info = {"documents": session.scalar(select(func.count()).select_from(Document).where(Document.course_id == course.id)),
                      "questions": session.scalar(select(func.count()).select_from(Question).where(Question.course_id == course.id)),
                      "reviews": session.scalar(select(func.count()).select_from(ReviewLog).join(Question, Question.id == ReviewLog.question_id).where(Question.course_id == course.id))}
        return page(request, "course.html", course=course, metrics=metrics, documents=docs, journal=journal_text(session, course.id), purge_info=purge_info)
    except (HTTPException, ValueError) as exc:
        return error(request, exc)


@router.post("/courses/{slug}/update")
def course_update(slug: str, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        course = courses._get_course(session, slug)
        body = operations.CourseUpdate(name=str(form.get("name", "")), description=course.description, tags=[t.name for t in course.tags])
        session.rollback()
        operations.update_course(slug, body, session, request.app.state.settings)
        return redirect(f"/ui/courses/{slug}")
    except (HTTPException, ValidationError, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/courses/{slug}/delete")
def course_delete(slug: str, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        operations.delete_course(slug, session, request.app.state.settings)
        return redirect("/ui/courses")
    except (HTTPException, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/courses/{slug}/purge")
def course_purge(slug: str, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        if str(form.get("confirm", "")).strip() != slug:
            raise ValueError(f"Para eliminar la asignatura escribe exactamente su identificador: {slug}")
        summary = purge_course(session, request.app.state.settings, slug)
        return redirect(f"/ui/courses?deleted={slug}&questions={summary['questions']}&documents={summary['documents']}")
    except (HTTPException, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/courses/{slug}/upload")
def upload(slug: str, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        file = form.get("file")
        if not file or not getattr(file, "filename", ""):
            raise HTTPException(422, "Selecciona un archivo Markdown o de texto.")
        name = file.filename
        if name.lower().endswith(".txt"):
            file.filename = name[:-4] + ".md"
        elif not name.endswith(".md"):
            raise HTTPException(422, "Solo se admiten archivos .md o .txt.")
        settings = request.app.state.settings
        doc = courses.upload_document(slug, file, session, settings, request.app.state.embedder)
        document = session.get(Document, doc["id"])
        if not request.app.state.ui_options.generation_require_confirmation and not (settings.lint_errors_block_generation and document.lint_status == "error"):
            enqueue_generation(session, [document.id], settings)
        return redirect(f"/ui/documents/{document.id}")
    except (HTTPException, ValueError, UnicodeError) as exc:
        session.rollback()
        return error(request, exc)


@router.get("/documents/{document_id}")
def document_detail(document_id: int, request: Request, session: Session = Depends(get_session)):
    try:
        document = course_document(session, document_id)
        chunks = [c for c in document.chunks if c.retired_at is None]
        summary = {}
        for section in (document.lint_report or {}).get("sections", []):
            for issue in section.get("issues", []):
                entry = summary.setdefault(issue["id"], {"id": issue["id"], "severity": issue["severity"], "count": 0, "message": issue["message"], "sections": []})
                entry["count"] += 1
                if len(entry["sections"]) < 5:
                    entry["sections"].append((section.get("heading_path") or "Documento").rsplit(" > ", 1)[-1])
        lint_summary = sorted(summary.values(), key=lambda e: (e["severity"] != "error", e["id"]))
        return page(request, "document.html", document=document, chunks=chunks, estimate_tokens=estimate_tokens, lint_summary=lint_summary)
    except HTTPException as exc:
        return error(request, exc)


@router.post("/documents/{document_id}/reingest")
def reingest(document_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        doc = course_document(session, document_id)
        settings = request.app.state.settings
        markdown = course_path(settings, doc.course.slug, doc.relative_path).read_text(encoding="utf-8")
        doc, outcome = ingest_document(session, doc.course, doc.relative_path, markdown, settings, request.app.state.embedder)
        if outcome != "unchanged" and not request.app.state.ui_options.generation_require_confirmation and not (settings.lint_errors_block_generation and doc.lint_status == "error"):
            enqueue_generation(session, [doc.id], settings)
        return redirect(f"/ui/documents/{document_id}")
    except (HTTPException, ValueError, OSError, UnicodeError) as exc:
        session.rollback()
        return error(request, exc)


@router.get("/generation")
def generation(request: Request, session: Session = Depends(get_session)):
    docs = session.scalars(select(Document).where(Document.deleted_at.is_(None)).order_by(Document.id.desc())).all()
    settings = request.app.state.settings
    rows = []
    for doc in docs:
        chunks = []
        for chunk in doc.chunks:
            if chunk.retired_at is not None:
                continue
            count = session.scalar(select(func.count(Question.id)).where(Question.chunk_id == chunk.id, Question.status == "active"))
            chunks.append({"chunk": chunk, "active": count, "target": generation_payload(session, doc, chunk, settings)["target_count"]})
        rows.append({"document": doc, "chunks": chunks})
    return page(request, "generation.html", rows=rows, settings=settings)


@router.post("/documents/{document_id}/generate")
def generate(document_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        doc = course_document(session, document_id)
        settings = request.app.state.settings
        if settings.lint_errors_block_generation and doc.lint_status == "error" and form.get("confirm_lint") != "yes":
            raise HTTPException(409, "El documento tiene errores de lint; confirma expresamente la generación.")
        chunk_id = str(form.get("chunk_id", ""))
        heading = str(form.get("heading_path", ""))
        begin_write(session)
        selected = [c for c in doc.chunks if c.retired_at is None and (not chunk_id or str(c.id) == chunk_id) and (not heading or c.heading_path == heading)]
        if not selected and (chunk_id or heading):
            raise HTTPException(404, "Fragmento o sección no encontrados.")
        selected_ids = {chunk.id for chunk in selected}
        # El servicio selecciona con las mismas reglas de cobertura, límite y duplicados que la API.
        # Descartamos dentro de la misma transacción los candidatos fuera de la selección solicitada.
        ids = generate_more(session, doc, settings, len(doc.chunks))
        for job_id in ids:
            job = session.get(Job, job_id)
            if job.chunk_id not in selected_ids:
                session.delete(job)
        session.commit()
        return redirect("/ui/queue")
    except (HTTPException, ValueError) as exc:
        session.rollback()
        return error(request, exc)


def queue_data(request, session):
    settings = request.app.state.settings
    state = queue.queue_state(request, session, settings)
    jobs = session.scalars(select(Job).order_by(Job.id.desc())).all()
    runs = session.scalars(select(GenerationRun).order_by(GenerationRun.id.desc())).all()
    durations = {}
    for run in runs:
        if run.duration_ms > 0:
            durations.setdefault(run.kind, []).append(run.duration_ms / 1000)
    medians = {kind: statistics.median(values) for kind, values in durations.items()}
    latest_runs = {}
    for run in runs:
        latest_runs.setdefault(run.job_id, run)
    # El esquema no guarda la fecha de inicio de una reserva; medimos desde la primera observación.
    if not hasattr(request.app.state, "ui_claimed_since"):
        request.app.state.ui_claimed_since = {}
    observed = request.app.state.ui_claimed_since
    current_ids = {job.id for job in jobs if job.status == "claimed"}
    for job_id in list(observed):
        if job_id not in current_ids:
            observed.pop(job_id, None)
    for job in jobs:
        median = medians.get(job.type)
        if job.status == "claimed":
            started = observed.setdefault(job.id, time.monotonic())
            job.ui_eta = max(0, median - (time.monotonic() - started)) if median is not None else None
        else:
            job.ui_eta = median
        job.ui_result = latest_runs.get(job.id)
    pending = [j for j in jobs if j.status in ("pending", "claimed")]
    queue_eta = sum(j.ui_eta for j in pending) if pending and all(j.ui_eta is not None for j in pending) else None
    worker = state["worker"]
    if worker:
        worker["active"] = worker["last_contact_s"] < 3 * settings.queue_heartbeat_interval_s
    return {"state": state, "jobs": jobs, "queue_eta": queue_eta}


@router.get("/queue")
def queue_page(request: Request, session: Session = Depends(get_session)):
    return page(request, "queue.html", **queue_data(request, session))


@router.get("/queue/partial")
def queue_partial(request: Request, session: Session = Depends(get_session)):
    return page(request, "queue_partial.html", **queue_data(request, session))


@router.post("/queue/gate")
def gate(request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        body = queue.GateWrite(mode=str(form.get("mode", "")), remaining=int(form.get("remaining") or 0), window_start=str(form.get("window_start") or "") or None, window_end=str(form.get("window_end") or "") or None)
        queue.set_gate(body, session, request.app.state.settings)
        return redirect("/ui/queue")
    except (ApiError, ValidationError, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/queue/stop")
def stop(request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    queue.stop_current(True, session, request.app.state.settings)
    return redirect("/ui/queue")


@router.post("/jobs/{job_id}/retry")
def retry(job_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    try:
        queue.retry_job(job_id, session)
        return redirect("/ui/queue")
    except ApiError as exc:
        return error(request, exc)


@router.get("/questions")
def questions(request: Request, session: Session = Depends(get_session)):
    params = request.query_params
    query = select(Question).join(Course, Question.course_id == Course.id)
    for name, column in (("course", Course.slug), ("document", Question.source_document_id), ("status", Question.status), ("origin", Question.origin)):
        value = params.get(name, "").strip()
        if value:
            query = query.where(column == value)
    verdict = params.get("verdict", "").strip()
    if verdict:
        query = query.where(select(Verification.id).where(Verification.target_kind == "question", Verification.target_id == Question.id, Verification.verdict == verdict).exists())
    tag = params.get("tag", "").strip()
    if tag:
        query = query.where(Course.tags.any(Tag.name == tag))
    try:
        page_number = max(1, int(params.get("page", "1")))
    except ValueError:
        page_number = 1
    limit = 30
    items = session.scalars(query.order_by(Question.created_at.desc(), Question.id).offset((page_number - 1) * limit).limit(limit + 1)).all()
    filters = dict(params)
    filters.pop("page", None)
    return page(request, "questions.html", questions=items[:limit], has_next=len(items) > limit, page_number=page_number, query_string=urlencode(filters), filters=filters, courses=session.scalars(select(Course).order_by(Course.name)).all(), documents=session.scalars(select(Document).where(Document.deleted_at.is_(None))).all(), tags=session.scalars(select(Tag).order_by(Tag.name)).all())


@router.get("/questions/{question_id}")
def question_detail(question_id: str, request: Request, session: Session = Depends(get_session)):
    question = session.get(Question, question_id)
    if question is None:
        return error(request, HTTPException(404, "Pregunta no encontrada"))
    chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
    run = session.get(GenerationRun, question.run_id) if question.run_id else None
    checks = session.scalars(select(Verification).where(Verification.target_kind == "question", Verification.target_id == question.id).order_by(Verification.created_at.desc())).all()
    return page(request, "question.html", question=question, chunk=chunk, run=run, checks=checks)


@router.get("/sources")
def sources_page(request: Request, course: str = "", session: Session = Depends(get_session)):
    from ..models import Source
    from ..routers.sources import serialize_source
    all_courses = session.scalars(select(Course).order_by(Course.name)).all()
    query = select(Source).join(Course).order_by(Source.id.desc())
    if course:
        query = query.where(Course.slug == course)
    sources = session.scalars(query).all()
    items = [(source, serialize_source(source, request.app.state.settings)) for source in sources]
    counts = []
    for key, label in (("created", "nuevas"), ("duplicate", "duplicadas"), ("rejected", "rechazadas")):
        value = request.query_params.get(key, "0")
        if value.isdigit() and int(value):
            counts.append(f"{int(value)} {label}")
    message = "Subida terminada: " + ", ".join(counts) + "." if counts else None
    return page(request, "sources.html", courses=all_courses, items=items, selected_course=course, message=message)


@router.post("/sources/upload")
def source_upload(request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..routers.sources import find_course
    from ..services.sources import add_source
    slug = str(form.get("course", ""))
    course = find_course(session, slug)
    files = form.getlist("files")
    if not files or not all(getattr(file, "filename", "") for file in files):
        raise ApiError(422, "unsupported_media", "Selecciona al menos un archivo.")
    counts = {"created": 0, "duplicate": 0, "rejected": 0}
    for file in files:
        source, outcome = add_source(session, course, file.filename, file.file, str(form.get("role", "")), request.app.state.settings, request.app.state.embedder)
        if outcome == "duplicate":
            counts["duplicate"] += 1
        elif source.extract_status == "rejected":
            counts["rejected"] += 1
        else:
            counts["created"] += 1
    return redirect("/ui/sources?" + urlencode({"course": slug, **counts}))


@router.get("/sources/{source_id}")
def source_page(source_id: int, request: Request, session: Session = Depends(get_session)):
    from ..routers.sources import find_source, serialize_source
    source = find_source(session, source_id)
    return page(request, "source.html", source=source, metadata=serialize_source(source, request.app.state.settings))


@router.post("/sources/{source_id}/delete")
def source_delete(source_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..routers.sources import find_source
    from ..services.sources import delete_source
    source = find_source(session, source_id)
    slug = source.course.slug
    delete_source(session, source, request.app.state.settings)
    return redirect(f"/ui/sources?course={slug}")


# El constructor comparte los servicios y las transacciones del Core.
def build_or_404(session, build_id):
    from ..models import NoteBuild
    build = session.get(NoteBuild, build_id)
    if build is None:
        raise HTTPException(404, "Construcción no encontrada")
    return build


def build_sources(session, build):
    from ..models import NoteBuildSource, Source
    return list(session.scalars(select(Source).join(NoteBuildSource).where(
        NoteBuildSource.build_id == build.id).order_by(NoteBuildSource.ordinal)))


@router.get("/builds")
def builds_list(request: Request, course: str = "", session: Session = Depends(get_session)):
    from ..models import NoteBuild
    query = select(NoteBuild, Course).join(Course, NoteBuild.course_id == Course.id).order_by(NoteBuild.id.desc())
    if course:
        query = query.where(Course.slug == course)
    return page(request, "builds.html", builds=session.execute(query).all(),
                courses=session.scalars(select(Course).order_by(Course.name)).all(), selected_course=course)


def selected_build_sources(session, course, ids):
    from ..models import Source
    sources = []
    for value in ids:
        try:
            source = session.get(Source, int(value))
        except (TypeError, ValueError):
            raise HTTPException(422, "Identificador de fuente inválido.")
        if source is None or source.course_id != course.id or source.extract_status != "ok":
            raise HTTPException(422, "Las fuentes deben estar extraídas y pertenecer a la asignatura.")
        sources.append(source)
    return sources


@router.get("/courses/{slug}/builds/new")
def build_new(slug: str, request: Request, session: Session = Depends(get_session)):
    from ..models import Source
    course = courses._get_course(session, slug)
    sources = session.scalars(select(Source).where(Source.course_id == course.id, Source.extract_status == "ok").order_by(Source.id)).all()
    selected = request.query_params.getlist("source_ids")
    return page(request, "build_new.html", course=course, sources=sources, selected=selected)


@router.get("/courses/{slug}/builds/proposal")
def build_proposal(slug: str, request: Request, session: Session = Depends(get_session)):
    from ..services.builds import propose_mode
    course = courses._get_course(session, slug)
    sources = selected_build_sources(session, course, request.query_params.getlist("source_ids"))
    mode = propose_mode(session, course, sources, request.app.state.settings) if sources else None
    structure = "preserve" if sum(s.role == "base" for s in sources) == 1 else "free"
    return page(request, "build_proposal.html", proposal=mode, structure=structure, sources=sources)


@router.post("/courses/{slug}/builds")
def build_create(slug: str, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..services.builds import create_build, start_build
    try:
        begin_write(session)
        course = courses._get_course(session, slug)
        ids = [s.id for s in selected_build_sources(session, course, form.getlist("source_ids"))]
        build = create_build(session, course, ids, request.app.state.settings,
                             mode=str(form.get("mode") or "") or None,
                             structure=str(form.get("structure") or "") or None,
                             title=str(form.get("title") or "").strip() or None,
                             language=str(form.get("language") or "").strip() or None)
        start_build(session, build, request.app.state.settings, request.app.state.embedder)
        session.commit()
        return redirect(f"/ui/builds/{build.id}")
    except (ApiError, HTTPException, ValueError, OSError, NotImplementedError) as exc:
        session.rollback()
        return error(request, exc)


def build_data(request, session, build):
    from ..models import SourceUnit
    jobs = list(session.scalars(select(Job).where(Job.build_id == build.id).order_by(Job.id)))
    durations = {}
    for kind, duration in session.execute(select(GenerationRun.kind, GenerationRun.duration_ms).where(GenerationRun.duration_ms > 0)):
        durations.setdefault(kind, []).append(duration / 1000)
    medians = {kind: statistics.median(values) for kind, values in durations.items()}
    if not hasattr(request.app.state, "ui_claimed_since"):
        request.app.state.ui_claimed_since = {}
    observed = request.app.state.ui_claimed_since
    for job in jobs:
        median = medians.get(job.type)
        if job.status == "claimed":
            job.ui_eta = max(0, median - (time.monotonic() - observed.setdefault(job.id, time.monotonic()))) if median is not None else None
        else:
            observed.pop(job.id, None)
            job.ui_eta = median
    steps = [(label, [job for job in jobs if job.step in keys]) for label, keys in (
        ("Inventario", ("inventory",)), ("Esquema", ("outline", "integrate")), ("Referencias", ("refs",)),
        ("Redacción", ("section",)), ("Lint", ("lint",)), ("Verificación", ("verify",)),
        ("Reparación", ("fix",)), ("Cierre", ("finish", "close")))]
    pending = [j for j in jobs if j.status in ("pending", "claimed")]
    eta = sum(j.ui_eta for j in pending) if pending and all(j.ui_eta is not None for j in pending) else None
    sources = build_sources(session, build)
    units = [unit for source in sources if source.role == "base" for unit in source.units]
    report = build.report or {}
    report_ids = set(report.get("used_units", [])) | {item["unit_id"] for item in report.get("discarded", [])}
    report_units = {u.id: u for u in session.scalars(select(SourceUnit).where(SourceUnit.id.in_(report_ids)))} if report_ids else {}
    return dict(build=build, course=session.get(Course, build.course_id), sources=sources,
                units=units, report_units=report_units, jobs=jobs, steps=steps, eta=eta,
                document=session.get(Document, build.document_id) if build.document_id else None,
                failed=next((j for j in reversed(jobs) if j.status == "failed"), None))


@router.get("/builds/{build_id}")
def build_detail(build_id: int, request: Request, session: Session = Depends(get_session)):
    return page(request, "build_detail.html", **build_data(request, session, build_or_404(session, build_id)))


@router.get("/builds/{build_id}/partial")
def build_partial(build_id: int, request: Request, session: Session = Depends(get_session)):
    return page(request, "build_partial.html", **build_data(request, session, build_or_404(session, build_id)))


@router.post("/builds/{build_id}/cancel")
def build_cancel(build_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..services.builds import cancel_build
    try:
        begin_write(session)
        cancel_build(session, build_or_404(session, build_id))
        session.commit()
        return redirect(f"/ui/builds/{build_id}")
    except (ApiError, HTTPException) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/builds/{build_id}/retry-step")
def build_retry(build_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..services.builds import retry_step
    try:
        begin_write(session)
        retry_step(session, build_or_404(session, build_id))
        session.commit()
        return redirect(f"/ui/builds/{build_id}")
    except (ApiError, HTTPException) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/builds/{build_id}/outline")
def build_outline(build_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from ..services.builds import outline_coverage, update_outline, approve_outline
    try:
        begin_write(session)
        build = build_or_404(session, build_id)
        if build.status != "outline_ready" or not build.outline:
            raise HTTPException(409, "El esquema ya no está pendiente de aprobación.")
        old = build.outline
        topics = []
        for i, topic in enumerate(old["topics"]):
            title = str(form.get(f"title_{i}", "")).strip()
            objective = str(form.get(f"objective_{i}", "")).strip()
            if not title:
                raise HTTPException(422, "Cada tema necesita un título.")
            topics.append({**topic, "title": title, "objective": objective, "unit_ids": []})
        units = [unit for source in build_sources(session, build) if source.role == "base" for unit in source.units]
        discarded = []
        for unit in units:
            choice = str(form.get(f"unit_{unit.id}", ""))
            if choice == "discard":
                reason = str(form.get(f"reason_{unit.id}", ""))
                if reason not in ("duplicate_of", "non_content", "out_of_scope"):
                    raise HTTPException(422, f"Selecciona un motivo para descartar la unidad {unit.id}.")
                item = {"unit_id": unit.id, "reason": reason}
                if reason == "duplicate_of":
                    duplicate = str(form.get(f"duplicate_{unit.id}", ""))
                    if not duplicate.isdigit() or int(duplicate) not in {u.id for u in units} or int(duplicate) == unit.id:
                        raise HTTPException(422, f"Indica una unidad duplicada válida para {unit.id}.")
                    item["duplicate_of"] = int(duplicate)
                discarded.append(item)
            elif choice.isdigit() and int(choice) < len(topics):
                topics[int(choice)]["unit_ids"].append(unit.id)
            else:
                raise HTTPException(422, f"Asigna o descarta la unidad {unit.id}.")
        outline = {**old, "topics": topics, "discarded": discarded}
        if outline_coverage(outline, [unit.id for unit in units]):
            raise HTTPException(422, "El esquema debe contabilizar todas las unidades base.")
        update_outline(session, build, outline)
        if form.get("action") == "approve":
            approve_outline(session, build, request.app.state.settings, request.app.state.embedder)
        session.commit()
        return redirect(f"/ui/builds/{build.id}")
    except (ApiError, HTTPException, ValueError) as exc:
        session.rollback()
        return error(request, exc)


@router.post("/documents/{document_id}/improve")
def document_improve(document_id: int, request: Request, form=Depends(csrf), session: Session = Depends(get_session)):
    from io import BytesIO
    from ..models import NoteBuildSource, Source
    from ..services.builds import create_build, start_build
    from ..services.sources import add_source
    try:
        document = course_document(session, document_id)
        if document.lint_status not in ("warn", "error"):
            raise HTTPException(409, "Este apunte no tiene avisos de lint.")
        sources = list(session.scalars(select(Source).join(NoteBuildSource).where(
            NoteBuildSource.build_id == document.build_id, Source.role == "base").order_by(NoteBuildSource.ordinal))) if document.build_id else []
        if not sources:
            markdown = course_path(request.app.state.settings, document.course.slug, document.relative_path).read_bytes()
            source, _ = add_source(session, document.course, f"documento-{document.id}.md", BytesIO(markdown), "base", request.app.state.settings, request.app.state.embedder)
            if source.role != "base":
                raise HTTPException(409, "El contenido ya existe como fuente de referencia; selecciona una fuente base.")
            sources = [source]
        build = create_build(session, document.course, [s.id for s in sources], request.app.state.settings,
                             mode="synthesis", structure="preserve", title=document.title, language=None)
        start_build(session, build, request.app.state.settings, request.app.state.embedder)
        session.commit()
        return redirect(f"/ui/builds/{build.id}")
    except (ApiError, HTTPException, ValueError, OSError, NotImplementedError) as exc:
        session.rollback()
        return error(request, exc)


@router.get("/settings")
def settings_page(request: Request, session: Session = Depends(get_session)):
    import sqlite3
    import sys
    from importlib.metadata import PackageNotFoundError, version
    from urllib.parse import urlsplit, urlunsplit
    from sqlalchemy import text
    from ..scheduler.fsrs import FSRSScheduler
    from ..services.backup import backup_status

    settings = request.app.state.settings
    values = settings.model_dump(mode="json")
    groups = {}
    for key, value in values.items():
        if any(secret in key.lower() for secret in ("token", "secret", "password", "api_key")):
            # Los límites en tokens no son credenciales.
            if "tokens" not in key.lower():
                continue
        if isinstance(value, str) and key.endswith("_url"):
            parsed = urlsplit(value)
            if parsed.username or parsed.password or parsed.query or parsed.fragment:
                host = parsed.hostname or ""
                if parsed.port:
                    host += f":{parsed.port}"
                value = urlunsplit((parsed.scheme, host, parsed.path, "", ""))
        group = key.split("_", 1)[0].upper()
        groups.setdefault(group, []).append((key.upper(), value))
    try:
        schema = session.execute(text("SELECT version_num FROM alembic_version")).scalar() or "desconocida"
    except Exception:
        session.rollback()
        schema = "no registrada"
    try:
        core_version = version("flashback-core")
    except PackageNotFoundError:
        core_version = "desconocida"
    try:
        vec_version = session.execute(text("SELECT vec_version()")).scalar()
    except Exception:
        session.rollback()
        vec_version = "no disponible"
    devices = [(mask_token(token), role) for token, role in load_devices(settings.devices_path).items()]
    versions = {"Core": core_version, "Esquema Alembic": schema,
                "Planificador": FSRSScheduler.version, "Python": sys.version.split()[0],
                "SQLite": sqlite3.sqlite_version, "sqlite-vec": vec_version}
    return page(request, "settings.html", groups=groups, devices=devices, versions=versions,
                backups=backup_status(session, settings))


@router.post("/settings/backup")
def settings_backup(request: Request, form=Depends(csrf)):
    from ..services.backup import backup_db, dump_questions
    db_copy = backup_db(request.app.state.settings)
    questions_copy = dump_questions(request.app.state.settings, force=True)
    if not db_copy or not questions_copy:
        return error(request, OSError("No se pudo completar la copia. Revisa el registro del Core."), 503)
    return redirect("/ui/settings")
