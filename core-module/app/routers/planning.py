## @file planning.py
# @brief API de grupos y snapshots de preguntas online basada en el mismo planificador del Core.

"""Snapshots online y administración de grupos de repaso."""

import random
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_scheduler, get_session, get_settings
from ..mobile_dto import GroupDTO
from ..models import Course, ReviewGroup
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.planning import build_daily_plan

## @brief Router de planificación; cada ruta distingue permisos review/admin mediante sus dependencias.
router = APIRouter(tags=["planning"])


## @brief Entrada validada para crear o reemplazar un grupo.
# @details El peso es una proporción positiva finita, el nombre contiene texto y enabled es un booleano
# estricto.
class GroupWrite(BaseModel):
    # weight representa proporción relativa, no una cuota fija; enabled desactiva selección automática sin borrar datos.
    ## @brief Nombre único de 1–120 caracteres, con algún carácter no vacío.
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    ## @brief Peso relativo positivo y finito; determina proporción de turnos entre grupos.
    weight: float = Field(default=1, gt=0, allow_inf_nan=False, strict=True)
    ## @brief Habilita selección automática; False mantiene disponible la selección manual explícita.
    enabled: StrictBool = True


## @brief Selecciona el grupo único al que pertenecerá un curso.
# @details Solo admite IDs enteros positivos; el handler comprueba que el grupo existe antes de confirmar la
# referencia.
class GroupAssignment(BaseModel):
    ## @brief ID positivo del grupo destino que recibirá el curso.
    group_id: int = Field(gt=0)


## @brief Respuesta visible de una MCQ dentro de un snapshot online.
# @details La identidad corresponde a su posición tras barajar y no debe persistirse como identidad global de
# una opción.
class Option(BaseModel):
    # id solo identifica una posición en este snapshot barajado; no se persiste como identidad global de respuesta.
    ## @brief Índice textual de la opción después de barajar, estable solo en este snapshot.
    id: str
    ## @brief Texto original de respuesta correcta o distractor validado.
    text: str


## @brief Pregunta elegida con opciones y metadatos que explican su prioridad.
# @details Incluye la solución para corregir localmente y el estado temporal FSRS de la selección; no
# sustituye el catálogo de réplica para clientes offline.
class DueQuestion(BaseModel):
    # is_new y retrievability explican la elección; correct_option_id permite corregir sin otro viaje al servidor.
    ## @brief UUID estable de la pregunta del catálogo.
    id: str
    ## @brief Slug de la asignatura que identifica su procedencia en la API.
    course_slug: str
    ## @brief Grupo actual que participa en el reparto de esta selección.
    group_id: int
    ## @brief Discriminador del formato; el contrato actual solo sirve mcq.
    type: Literal["mcq"] = "mcq"
    ## @brief Enunciado que se presenta al usuario.
    statement: str
    ## @brief Una respuesta correcta y exactamente distractors_shown distractores distintos, ya barajados.
    options: list[Option]
    ## @brief ID de la única opción correcta dentro de options.
    correct_option_id: str
    ## @brief Texto que explica la solución tras responder.
    explanation: str
    ## @brief Vencimiento FSRS con UTC explícito; None cuando la pregunta es nueva sin programación.
    due: datetime | None
    ## @brief True si nunca se respondió según estado new, reps=0 y last_review ausente.
    is_new: bool
    ## @brief Estimación R del FSRS en el instante de selección; None para preguntas nuevas.
    retrievability: float | None


## @brief Snapshot del plan diario y consumo canónico al generarlo.
# @details Los presupuestos se calculan antes de descargar, sin restar las preguntas servidas; group_quotas
# describe solo esta selección, no una cuota permanente.
class DueResponse(BaseModel):
    # Los presupuestos restantes describen consumo confirmado del día local; group_quotas cuenta esta selección.
    ## @brief Preguntas ordenadas por el reparto y urgencia del plan de dominio.
    questions: list[DueQuestion]
    ## @brief Instante UTC usado para evaluar vencimiento y recuperabilidad.
    generated_at: datetime
    ## @brief Día local del usuario al que corresponden los cupos.
    local_date: date
    ## @brief Zona IANA usada para convertir instantes y delimitar el día.
    timezone: str
    ## @brief Número de logs aceptados en el día local.
    reviews_today: int
    ## @brief Preguntas cuya primera respuesta histórica cae en ese día local.
    new_answered_today: int
    ## @brief Máximo diario menos reseñas confirmadas, acotado a cero.
    daily_budget_remaining: int
    ## @brief Límite de nuevas menos primeras respuestas del día, acotado a cero.
    new_budget_remaining: int
    ## @brief Mapa ID de grupo:cantidad elegida en este snapshot concreto.
    group_quotas: dict[int, int]


## @brief Normaliza un grupo persistido al contrato móvil público.
# @details Añade UTC explícito a los timestamps históricos naive y conserva identidad, peso y habilitación sin
# modificar la fila.
# @param group Fila ReviewGroup cuya proyección pública se solicita.
# @return GroupDTO serializable con fechas con zona.
def group_dto(group):
    # Las fechas históricas de SQLite son UTC sin zona; el DTO les añade offset explícito para clientes móviles.
    return GroupDTO(id=group.id, name=group.name, weight=group.weight, enabled=group.enabled,
                    created_at=group.created_at.replace(tzinfo=timezone.utc),
                    updated_at=group.updated_at.replace(tzinfo=timezone.utc))


## @brief Resuelve un grupo existente por su identidad estable.
# @details Se comparte entre lecturas y operaciones de asignación para que ningún curso se vincule a un grupo
# desconocido.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param group_id ID estable del grupo de repaso que se consulta o modifica.
# @return ReviewGroup encontrado.
# @exception HTTPException 404 si el ID no existe.
def get_group(session, group_id):
    group = session.get(ReviewGroup, group_id)
    if group is None:
        raise HTTPException(404, "grupo desconocido")
    return group


## @brief Lista todos los grupos, incluidos los deshabilitados.
# @details Los ordena por ID y convierte cada fila a GroupDTO; deshabilitar altera selección automática, no
# visibilidad del catálogo.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Lista de GroupDTO.
@router.get("/review-groups", response_model=list[GroupDTO], dependencies=[Depends(require_role("review"))])
def list_groups(session: Session = Depends(get_session)):
    return [group_dto(g) for g in session.scalars(select(ReviewGroup).order_by(ReviewGroup.id))]


## @brief Obtiene la proyección pública de un único grupo.
# @details Resuelve su existencia mediante get_group y normaliza timestamps a UTC explícito.
# @param group_id ID estable del grupo de repaso que se consulta o modifica.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return GroupDTO del grupo solicitado.
# @exception HTTPException 404 si el grupo no existe.
@router.get("/review-groups/{group_id}", response_model=GroupDTO, dependencies=[Depends(require_role("review"))])
def read_group(group_id: int, session: Session = Depends(get_session)):
    return group_dto(get_group(session, group_id))


## @brief Crea un grupo con nombre único y peso positivo.
# @details La validación del DTO rechaza pesos no finitos y habilitación no booleana; la unicidad se confirma
# también en SQLite para resolver carreras de nombres.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return GroupDTO creado; la ruta responde 201.
# @exception HTTPException 409 si el nombre ya está ocupado.
@router.post("/review-groups", response_model=GroupDTO, status_code=201, dependencies=[Depends(require_role("admin"))])
def create_group(body: GroupWrite, session: Session = Depends(get_session)):
    group = ReviewGroup(name=body.name.strip(), weight=body.weight, enabled=body.enabled)
    session.add(group)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre de grupo ya existe") from exc
    return group_dto(group)


## @brief Reemplaza nombre, peso y habilitación sin cambiar identidad.
# @details BEGIN IMMEDIATE serializa lectura y edición; un nombre repetido revierte la transacción. Las
# preguntas y estados del grupo permanecen ligados a sus cursos.
# @param group_id ID estable del grupo de repaso que se consulta o modifica.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return GroupDTO actualizado.
# @exception HTTPException 404 si el grupo no existe.
# @exception HTTPException 409 si el nuevo nombre colisiona.
@router.put("/review-groups/{group_id}", response_model=GroupDTO, dependencies=[Depends(require_role("admin"))])
def update_group(group_id: int, body: GroupWrite, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    group = get_group(session, group_id)
    group.name, group.weight, group.enabled = body.name.strip(), body.weight, body.enabled
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre de grupo ya existe") from exc
    return group_dto(group)


## @brief Retira un grupo después de reasignar explícitamente sus cursos.
# @details General id=1 permanece como destino por defecto. Si hay cursos exige reassign_to, comprueba destino
# distinto y hace flush de las referencias antes del borrado.
# @param group_id ID estable del grupo de repaso que se consulta o modifica.
# @param reassign_to Grupo destino opcional al borrar otro; obligatorio si todavía tiene cursos asociados.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto deleted y número reassigned de cursos movidos.
# @exception HTTPException 404 si el grupo o destino no existen.
# @exception HTTPException 409 al borrar General o un grupo ocupado sin destino.
# @exception HTTPException 422 si el destino coincide con el grupo retirado.
@router.delete("/review-groups/{group_id}", dependencies=[Depends(require_role("admin"))])
def delete_group(group_id: int, reassign_to: int | None = Query(None, gt=0), session: Session = Depends(get_session)):
    # General conserva el destino por defecto; reassign_to mueve explícitamente cursos antes de retirar otro grupo.
    session.execute(text("BEGIN IMMEDIATE"))
    group = get_group(session, group_id)
    if group_id == 1:
        raise HTTPException(409, "General es el grupo de destino por defecto y no se elimina")
    courses = list(session.scalars(select(Course).where(Course.review_group_id == group_id)))
    if courses and reassign_to is None:
        raise HTTPException(409, "el grupo tiene asignaturas; especifica reassign_to")
    if reassign_to is not None:
        if reassign_to == group_id:
            raise HTTPException(422, "el destino debe ser otro grupo")
        get_group(session, reassign_to)
        for course in courses:
            course.review_group_id = reassign_to
        session.flush()
    session.delete(group)
    session.commit()
    return {"deleted": group_id, "reassigned": len(courses)}


## @brief Vincula un curso existente a un único grupo de planificación.
# @details Comprueba ambas identidades bajo bloqueo y confirma la nueva pertenencia; los triggers publican el
# delta sin modificar preguntas, tags ni memoria.
# @param slug Identificador legible e inmutable de la asignatura en API y filesystem.
# @param body Cuerpo validado por el DTO de la ruta; sus campos determinan la operación solicitada.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @return Objeto course_slug y review_group_id confirmados.
# @exception HTTPException 404 si el curso o grupo no existen.
@router.put("/courses/{slug}/review-group", dependencies=[Depends(require_role("admin"))])
def assign_group(slug: str, body: GroupAssignment, session: Session = Depends(get_session)):
    # Cambiar el grupo altera reparto/estadísticas y genera deltas, conservando preguntas y estados FSRS del curso.
    session.execute(text("BEGIN IMMEDIATE"))
    course = session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise HTTPException(404, "asignatura desconocida")
    get_group(session, body.group_id)
    course.review_group_id = body.group_id
    session.commit()
    return {"course_slug": slug, "review_group_id": course.review_group_id}


## @brief Genera un snapshot online de selección diaria y opciones MCQ barajadas.
# @details Fija un snapshot de lectura, solicita el plan de dominio y convierte candidatos en DueQuestion.
# Muestrea exactamente distractors_shown y conserva la identidad de la correcta mientras baraja las
# posiciones.
# @param course_slugs Filtro opcional de slugs; se combina con group_ids sin consumir cupo por lectura.
# @param group_ids Filtro opcional de IDs de grupo que delimita los cursos elegibles.
# @param limit Máximo de registros o elementos a procesar en esta llamada, sin consumir cupo por descargar.
# @param mode auto usa grupos habilitados; manual exige filtros explícitos y admite grupos deshabilitados.
# @param session Sesión SQLAlchemy de la operación; mantiene lecturas y cambios dentro de su transacción.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param scheduler Planificador propio que aplica las reglas versionadas de FSRS.
# @return DueResponse con preguntas, cupos consumidos/restantes, fecha local y reparto efectivo.
# @exception HTTPException 404 si los filtros mencionan cursos o grupos desconocidos.
# @exception HTTPException 422 si la selección manual no tiene filtros explícitos.
# @note No consume presupuesto al descargar. Los IDs de opciones solo identifican posiciones dentro de este
# snapshot.
@router.get("/questions/due", response_model=DueResponse, dependencies=[Depends(require_role("review"))])
def due_questions(course_slugs: list[str] | None = Query(None, max_length=100),
                  group_ids: list[int] | None = Query(None, max_length=100),
                  limit: int = Query(100, ge=1, le=500), mode: Literal["auto", "manual"] = "auto",
                  session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
                  scheduler: Scheduler = Depends(get_scheduler)):
    # course_slugs/group_ids filtran el catálogo; manual exige selección explícita y admite grupos deshabilitados.
    # El snapshot de lectura alinea candidatos y consumo diario, sin gastar cupo por servir o descargar el plan.
    session.execute(text("BEGIN"))
    try:
        plan = build_daily_plan(session, settings, scheduler, limit=limit,
                                course_slugs=course_slugs, group_ids=group_ids, manual=mode == "manual")
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    questions = []
    for candidate in plan.pop("candidates"):
        payload = candidate.question.payload
        options = [(payload["answer"], True)] + [(s, False) for s in random.sample(payload["distractors"], settings.distractors_shown)]
        # Cada par conserva texto/es_correcta durante el barajado; correct_id se calcula sobre las posiciones finales.
        random.shuffle(options)
        correct_id = next(str(i) for i, (_, correct) in enumerate(options) if correct)
        questions.append(DueQuestion(id=candidate.question.id, course_slug=candidate.course.slug,
            group_id=candidate.course.review_group_id, statement=payload["statement"],
            options=[Option(id=str(i), text=value) for i, (value, _) in enumerate(options)],
            correct_option_id=correct_id, explanation=payload.get("explanation", ""),
            due=candidate.state.due.replace(tzinfo=timezone.utc) if candidate.state.due else None,
            is_new=candidate.is_new, retrievability=candidate.retrievability))
    return DueResponse(questions=questions, **plan)
