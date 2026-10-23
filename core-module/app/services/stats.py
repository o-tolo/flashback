## @file stats.py
# @brief Contadores canónicos del catálogo, cobertura de fragmentos y racha por meta.

"""Métricas canónicas y cobertura compartida con generación manual."""

from collections import Counter
from datetime import datetime, timezone

from sqlalchemy import select

from ..models import Course, Document, DocumentChunk, Question, QuestionState, ReviewGroup, ReviewLog
from .mcq import is_valid_mcq
from .planning import daily_usage, local_day_bounds
from .questions import review_state_is_valid
from .reviews import current_streak


## @brief Mide cuántos fragmentos vigentes de un curso tienen preguntas repasables.
# @details El denominador solo usa chunks no retirados de documentos presentes. counts suma MCQ activas con
# payload y estado válidos por chunk; preguntas manuales sin fragmento no cubren contenido arbitrario.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param course_id Identificador entero de la asignatura que delimita los datos de la operación.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @return Diccionario con total/covered/uncovered_chunks, ratio y detalle por fragmento; ratio vale cero si no
# hay chunks.
def coverage(session, course_id, settings):
    # Solo chunks vigentes de documentos presentes forman el denominador; counts exige MCQ activa y estado válido.
    # Una pregunta manual sin chunk no cubre fragmentos y ratio=0 evita división por cero en cursos vacíos.
    chunks = list(session.scalars(select(DocumentChunk).join(Document).where(
        Document.course_id == course_id, Document.deleted_at.is_(None), DocumentChunk.retired_at.is_(None)
    ).order_by(DocumentChunk.document_id, DocumentChunk.ordinal, DocumentChunk.id)))
    counts = Counter()
    for question, state in session.execute(select(Question, QuestionState).join(QuestionState).where(
        Question.course_id == course_id, Question.status == "active", Question.type == "mcq")):
        if review_state_is_valid(state) and is_valid_mcq(question.payload, settings):
            counts[question.chunk_id] += 1
    covered = sum(counts[c.id] > 0 for c in chunks)
    return {"total_chunks": len(chunks), "covered_chunks": covered,
            "uncovered_chunks": len(chunks) - covered,
            "ratio": covered / len(chunks) if chunks else 0.0,
            "chunks": [{"id": c.id, "document_id": c.document_id, "ordinal": c.ordinal,
                        "heading_path": c.heading_path, "active_questions": counts[c.id]} for c in chunks]}


## @brief Combina racha por meta, días activos y consumo del día local.
# @details Comparte now con daily_usage y current_streak para que fechas y contadores describan el mismo
# instante. No transforma elapsed_ms en duración de sesión.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param now Instante de referencia para el cálculo; None usa la hora actual cuando la función lo admite.
# @return Diccionario con streak, active_days_streak, goal, today_reviews, goal_met_today y referencia
# temporal.
def streak_summary(session, settings, now=None):
    # La meta cuenta reseñas del día local; active_days_streak conserva por separado los días con alguna respuesta.
    now = now or datetime.now(timezone.utc)
    day, reviews, _ = daily_usage(session, settings, now)
    return {"streak": current_streak(session, settings, now=now),
            "active_days_streak": current_streak(session, settings, goal=1, now=now),
            "timezone": settings.user_timezone, "goal": settings.daily_review_goal,
            "today_reviews": reviews, "goal_met_today": reviews >= settings.daily_review_goal,
            "local_date": day, "calculated_at": now}


## @brief Crea un bloque independiente de métricas con todos sus contadores a cero.
# @details Cada llamada crea dict nuevos para states y coverage, evitando que agregar un curso modifique
# accidentalmente los contadores de otro.
# @return Diccionario nuevo con el esquema de métricas canónicas.
def _empty():
    # Cada llamada crea contadores anidados independientes para agregar cursos/grupos sin compartir mutaciones.
    return {"active": 0, "suspended": 0, "stale": 0, "reviewable": 0, "new": 0, "due": 0,
            "reviews_today": 0, "questions_reviewed_today": 0,
            "states": {"new": 0, "learning": 0, "review": 0, "relearning": 0},
            "coverage": {"total_chunks": 0, "covered_chunks": 0, "uncovered_chunks": 0, "ratio": 0.0}}


## @brief Calcula métricas globales y desglosadas por asignatura y grupo actual.
# @details naive compara vencimientos UTC; start/end delimitan el día local. by_course cuenta filas
# editoriales y material repasable por separado; seen distingue logs de preguntas únicas. La agregación usa la
# asignación de grupo actual, sin inventar pertenencia histórica.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param now Instante de referencia para el cálculo; None usa la hora actual cuando la función lo admite.
# @return Diccionario con global, courses, groups, daily_usage y fecha/hora/zona de referencia.
# @note El llamador fija un snapshot de lectura para que todos los contadores describan los mismos datos
# confirmados.
def overview(session, settings, now=None):
    # naive sirve para comparar fechas SQLite UTC; start/end son límites del día local, también convertidos a UTC.
    # by_course acumula el catálogo actual y después se agrega por su asignación de grupo vigente.
    now = now or datetime.now(timezone.utc)
    naive = now.astimezone(timezone.utc).replace(tzinfo=None)
    day, start, end = local_day_bounds(now, settings.user_timezone)
    courses = list(session.scalars(select(Course).order_by(Course.id)))
    groups = list(session.scalars(select(ReviewGroup).order_by(ReviewGroup.id)))
    by_course = {c.id: _empty() for c in courses}
    questions = list(session.execute(select(Question, QuestionState).outerjoin(QuestionState)))
    for question, state in questions:
        metric = by_course[question.course_id]
        if question.status in ("active", "suspended", "stale"):
            metric[question.status] += 1
        if (question.status != "active" or question.type != "mcq" or not review_state_is_valid(state)
                or not is_valid_mcq(question.payload, settings)):
            continue
        metric["reviewable"] += 1
        metric["states"][state.state] += 1
        is_new = state.state == "new" and state.reps == 0 and state.last_review is None
        metric["new"] += is_new
        metric["due"] += not is_new and state.due is not None and state.due <= naive
    seen = {c.id: set() for c in courses}
    # reviews_today cuenta logs; seen elimina repeticiones del mismo UUID de pregunta para questions_reviewed_today.
    for question_id, course_id in session.execute(select(ReviewLog.question_id, Question.course_id).join(
        Question, Question.id == ReviewLog.question_id).where(ReviewLog.reviewed_at >= start, ReviewLog.reviewed_at < end)):
        by_course[course_id]["reviews_today"] += 1
        seen[course_id].add(question_id)
    for course in courses:
        by_course[course.id]["questions_reviewed_today"] = len(seen[course.id])
        by_course[course.id]["coverage"] = {k: v for k, v in coverage(session, course.id, settings).items() if k != "chunks"}
    ## @brief Agrega métricas ya calculadas de un conjunto de cursos.
    # @details Suma contadores y estados de by_course y recalcula ratio con el total de chunks, sin promediar
    # porcentajes de cursos de distinto tamaño.
    # @param ids Identificadores de cursos presentes en by_course que pertenecen al grupo o total solicitado.
    # @return Bloque nuevo de métricas agregadas.
    def aggregate(ids):
        # El ratio agregado se recalcula con la suma de chunks, no promediando coberturas de cursos de distinto tamaño.
        total = _empty()
        for course_id in ids:
            metric = by_course[course_id]
            for key in ("active", "suspended", "stale", "reviewable", "new", "due", "reviews_today", "questions_reviewed_today"):
                total[key] += metric[key]
            for key in total["states"]:
                total["states"][key] += metric["states"][key]
            for key in ("total_chunks", "covered_chunks", "uncovered_chunks"):
                total["coverage"][key] += metric["coverage"][key]
        count = total["coverage"]["total_chunks"]
        total["coverage"]["ratio"] = total["coverage"]["covered_chunks"] / count if count else 0.0
        return total
    _, reviews, new = daily_usage(session, settings, now)
    return {"calculated_at": now, "local_date": day, "timezone": settings.user_timezone,
            "global": aggregate(by_course),
            "courses": [{"id": c.id, "slug": c.slug, "group_id": c.review_group_id, **by_course[c.id]} for c in courses],
            "groups": [{"id": g.id, "name": g.name, "enabled": g.enabled,
                        **aggregate(c.id for c in courses if c.review_group_id == g.id)} for g in groups],
            "daily_usage": {"local_date": day, "reviews_today": reviews, "new_answered_today": new,
                            "daily_budget_remaining": max(0, settings.daily_question_budget - reviews),
                            "new_budget_remaining": max(0, settings.new_questions_per_day - new)}}
