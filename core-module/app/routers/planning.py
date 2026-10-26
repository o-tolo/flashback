## @file planning.py
# @brief Expone la administración de grupos y la selección diaria de preguntas online.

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

## @brief Agrupa las rutas de planificación con permisos review para consultar y admin para modificar.
router = APIRouter(tags=["planning"])


## @brief Valida los datos para crear o reemplazar un grupo.
class GroupWrite(BaseModel):
    ## @brief Exige un nombre de 1 a 120 caracteres, con al menos uno que no sea espacio en blanco.
    # @note La unicidad del nombre se comprueba al guardar el grupo.
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    ## @brief Fija un peso relativo positivo y finito para repartir turnos entre grupos.
    # @details Representa una proporción, sin reservar una cuota fija.
    weight: float = Field(default=1, gt=0, allow_inf_nan=False, strict=True)
    ## @brief Habilita la selección automática mediante un booleano estricto.
    # @details False conserva el grupo y permite seleccionarlo expresamente en modo manual.
    enabled: StrictBool = True


## @brief Valida la referencia al grupo único de una asignatura.
# @note La ruta comprueba que el grupo exista antes de confirmar la asignación.
class GroupAssignment(BaseModel):
    ## @brief Identifica el grupo destino mediante un entero positivo.
    group_id: int = Field(gt=0)


## @brief Presenta una opción de respuesta dentro de una selección online.
class Option(BaseModel):
    ## @brief Identifica la posición de la opción tras barajar, como índice textual desde cero.
    # @note Solo es válido dentro de esta selección; no identifica globalmente la respuesta.
    id: str
    ## @brief Conserva el texto de la respuesta correcta o del distractor validado.
    text: str


## @brief Reúne una pregunta seleccionada, sus opciones y su prioridad FSRS.
class DueQuestion(BaseModel):
    ## @brief Identifica la pregunta mediante su UUID estable del catálogo.
    id: str
    ## @brief Identifica la asignatura de procedencia mediante su slug.
    course_slug: str
    ## @brief Referencia el grupo actual de la asignatura usado en el reparto.
    group_id: int
    ## @brief Fija mcq como único formato servido.
    type: Literal["mcq"] = "mcq"
    ## @brief Contiene el enunciado que se presenta al usuario.
    statement: str
    ## @brief Reúne una respuesta correcta y distractors_shown distractores distintos, ya barajados.
    options: list[Option]
    ## @brief Identifica la opción correcta dentro de options para corregir localmente.
    correct_option_id: str
    ## @brief Explica la solución tras responder.
    explanation: str
    ## @brief Indica el vencimiento FSRS con zona UTC, o None si aún no está definido.
    due: datetime | None
    ## @brief Indica si state="new", reps=0 y last_review=None.
    is_new: bool
    ## @brief Expresa la recuperabilidad R de FSRS al seleccionar; vale None para preguntas nuevas.
    retrievability: float | None


## @brief Publica la selección del plan diario y el consumo canónico al generarla.
# @note Descargar las preguntas no descuenta los presupuestos informados.
class DueResponse(BaseModel):
    ## @brief Reúne las preguntas en el orden de reparto y urgencia del plan.
    questions: list[DueQuestion]
    ## @brief Indica el instante UTC usado para evaluar vencimiento y recuperabilidad.
    generated_at: datetime
    ## @brief Indica el día local del usuario al que corresponden los cupos.
    local_date: date
    ## @brief Identifica la zona IANA que delimita el día local.
    timezone: str
    ## @brief Cuenta las respuestas canónicas del día local, incluidas las repeticiones.
    reviews_today: int
    ## @brief Cuenta las preguntas cuya primera respuesta histórica cae en ese día local.
    new_answered_today: int
    ## @brief Indica max(0, daily_question_budget - reviews_today).
    daily_budget_remaining: int
    ## @brief Indica max(0, new_questions_per_day - new_answered_today).
    new_budget_remaining: int
    ## @brief Cuenta las preguntas elegidas por ID de grupo en esta selección.
    group_quotas: dict[int, int]


## @brief Convierte un grupo persistido al DTO público móvil.
# @param group Fila ReviewGroup que se publica.
# @return GroupDTO con created_at y updated_at marcados como UTC, sin cambiar su hora.
def group_dto(group):
    return GroupDTO(id=group.id, name=group.name, weight=group.weight, enabled=group.enabled,
                    created_at=group.created_at.replace(tzinfo=timezone.utc),
                    updated_at=group.updated_at.replace(tzinfo=timezone.utc))


## @brief Recupera un grupo por su ID o rechaza una referencia desconocida.
# @param session Sesión SQLAlchemy para consultar el grupo.
# @param group_id ID del grupo buscado.
# @return ReviewGroup encontrado.
# @exception HTTPException 404 si el ID no existe.
def get_group(session, group_id):
    group = session.get(ReviewGroup, group_id)
    if group is None:
        raise HTTPException(404, "grupo desconocido")
    return group


## @brief Recupera todos los grupos por ID ascendente, incluidos los deshabilitados.
# @param session Sesión SQLAlchemy para consultar los grupos.
# @return Lista de grupos convertidos a GroupDTO.
@router.get("/review-groups", response_model=list[GroupDTO], dependencies=[Depends(require_role("review"))])
def list_groups(session: Session = Depends(get_session)):
    return [group_dto(g) for g in session.scalars(select(ReviewGroup).order_by(ReviewGroup.id))]


## @brief Recupera el DTO público de un grupo.
# @param group_id ID del grupo solicitado.
# @param session Sesión SQLAlchemy para consultar el grupo.
# @return GroupDTO del grupo solicitado.
# @exception HTTPException 404 si el grupo no existe.
@router.get("/review-groups/{group_id}", response_model=GroupDTO, dependencies=[Depends(require_role("review"))])
def read_group(group_id: int, session: Session = Depends(get_session)):
    return group_dto(get_group(session, group_id))


## @brief Inserta un grupo con nombre único, peso y habilitación validados.
# @details Elimina espacios exteriores del nombre; la base de datos comprueba su unicidad.
# @param body Nombre, peso relativo y habilitación del nuevo grupo.
# @param session Sesión SQLAlchemy para insertar y confirmar el grupo.
# @return GroupDTO creado con estado HTTP 201.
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


## @brief Actualiza el nombre, peso y habilitación de un grupo.
# @details Elimina espacios exteriores del nombre y revierte los cambios si ya está ocupado.
# @param group_id ID del grupo que se actualiza.
# @param body Nombre, peso relativo y habilitación que reemplazan los valores actuales.
# @param session Sesión SQLAlchemy para consultar y confirmar los cambios.
# @return GroupDTO actualizado.
# @exception HTTPException 404 si el grupo no existe.
# @exception HTTPException 409 si el nuevo nombre colisiona.
@router.put("/review-groups/{group_id}", response_model=GroupDTO, dependencies=[Depends(require_role("admin"))])
def update_group(group_id: int, body: GroupWrite, session: Session = Depends(get_session)):
    # Reservamos la escritura con BEGIN IMMEDIATE antes de consultar el grupo.
    session.execute(text("BEGIN IMMEDIATE"))
    group = get_group(session, group_id)
    group.name, group.weight, group.enabled = body.name.strip(), body.weight, body.enabled
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre de grupo ya existe") from exc
    return group_dto(group)


## @brief Elimina un grupo y reasigna sus asignaturas al destino indicado.
# @details General, con ID 1, se conserva como destino por defecto.
# @param group_id ID del grupo que se elimina.
# @param reassign_to ID del grupo destino; obligatorio si hay asignaturas asociadas.
# @param session Sesión SQLAlchemy para reasignar las asignaturas y confirmar el borrado.
# @return Objeto con deleted igual al ID eliminado y reassigned igual al número de asignaturas movidas.
# @exception HTTPException 404 si el grupo o destino no existen.
# @exception HTTPException 409 al borrar General o un grupo ocupado sin destino.
# @exception HTTPException 422 si el destino coincide con el grupo retirado.
@router.delete("/review-groups/{group_id}", dependencies=[Depends(require_role("admin"))])
def delete_group(group_id: int, reassign_to: int | None = Query(None, gt=0), session: Session = Depends(get_session)):
    # Reservamos la escritura antes de comprobar el grupo y sus asignaturas.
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
        # Aplicamos las nuevas referencias con flush antes de borrar el grupo de origen.
        session.flush()
    session.delete(group)
    session.commit()
    return {"deleted": group_id, "reassigned": len(courses)}


## @brief Asigna una asignatura existente a un grupo de planificación.
# @param slug Slug de la asignatura que se reasigna.
# @param body ID del grupo destino, que debe existir.
# @param session Sesión SQLAlchemy para consultar las referencias y confirmar la asignación.
# @return Objeto con course_slug y review_group_id confirmados.
# @exception HTTPException 404 si el curso o grupo no existen.
@router.put("/courses/{slug}/review-group", dependencies=[Depends(require_role("admin"))])
def assign_group(slug: str, body: GroupAssignment, session: Session = Depends(get_session)):
    # Reservamos la escritura antes de comprobar la asignatura y el grupo destino.
    session.execute(text("BEGIN IMMEDIATE"))
    course = session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise HTTPException(404, "asignatura desconocida")
    get_group(session, body.group_id)
    course.review_group_id = body.group_id
    session.commit()
    return {"course_slug": slug, "review_group_id": course.review_group_id}


## @brief Genera la selección diaria online con opciones MCQ barajadas.
# @details Consulta candidatas y consumo diario en la misma transacción de lectura.
# @param course_slugs Hasta 100 slugs opcionales; el filtro se combina con group_ids.
# @param group_ids Hasta 100 IDs de grupo opcionales para delimitar las asignaturas elegibles.
# @param limit Máximo de preguntas devueltas, entre 1 y 500; por defecto, 100.
# @param mode auto usa grupos habilitados; manual exige algún filtro explícito y admite deshabilitados.
# @param session Sesión SQLAlchemy para consultar las candidatas y el consumo diario.
# @param settings Límites diarios, zona horaria y cantidad de distractores que se muestran.
# @param scheduler Planificador FSRS que calcula la recuperabilidad de las candidatas conocidas.
# @return DueResponse con preguntas, consumo, cupos restantes, fecha local y reparto por grupo.
# @exception HTTPException 404 si los filtros mencionan cursos o grupos desconocidos.
# @exception HTTPException 422 si la selección manual no tiene filtros explícitos.
# @note Descargar la selección no consume presupuesto.
@router.get("/questions/due", response_model=DueResponse, dependencies=[Depends(require_role("review"))])
def due_questions(course_slugs: list[str] | None = Query(None, max_length=100),
                  group_ids: list[int] | None = Query(None, max_length=100),
                  limit: int = Query(100, ge=1, le=500), mode: Literal["auto", "manual"] = "auto",
                  session: Session = Depends(get_session), settings: Settings = Depends(get_settings),
                  scheduler: Scheduler = Depends(get_scheduler)):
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
        # Barajamos las opciones conservando la marca de la correcta.
        random.shuffle(options)
        correct_id = next(str(i) for i, (_, correct) in enumerate(options) if correct)
        questions.append(DueQuestion(id=candidate.question.id, course_slug=candidate.course.slug,
            group_id=candidate.course.review_group_id, statement=payload["statement"],
            options=[Option(id=str(i), text=value) for i, (value, _) in enumerate(options)],
            correct_option_id=correct_id, explanation=payload.get("explanation", ""),
            due=candidate.state.due.replace(tzinfo=timezone.utc) if candidate.state.due else None,
            is_new=candidate.is_new, retrievability=candidate.retrievability))
    return DueResponse(questions=questions, **plan)
