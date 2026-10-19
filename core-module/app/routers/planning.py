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

router = APIRouter(tags=["planning"])


class GroupWrite(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    weight: float = Field(default=1, gt=0, allow_inf_nan=False, strict=True)
    enabled: StrictBool = True


class GroupAssignment(BaseModel):
    group_id: int = Field(gt=0)


class Option(BaseModel):
    id: str
    text: str


class DueQuestion(BaseModel):
    id: str
    course_slug: str
    group_id: int
    type: Literal["mcq"] = "mcq"
    statement: str
    options: list[Option]
    correct_option_id: str
    explanation: str
    due: datetime | None
    is_new: bool
    retrievability: float | None


class DueResponse(BaseModel):
    questions: list[DueQuestion]
    generated_at: datetime
    local_date: date
    timezone: str
    reviews_today: int
    new_answered_today: int
    daily_budget_remaining: int
    new_budget_remaining: int
    group_quotas: dict[int, int]


def group_dto(group):
    return GroupDTO(id=group.id, name=group.name, weight=group.weight, enabled=group.enabled,
                    created_at=group.created_at.replace(tzinfo=timezone.utc),
                    updated_at=group.updated_at.replace(tzinfo=timezone.utc))


def get_group(session, group_id):
    group = session.get(ReviewGroup, group_id)
    if group is None:
        raise HTTPException(404, "grupo desconocido")
    return group


@router.get("/review-groups", response_model=list[GroupDTO], dependencies=[Depends(require_role("review"))])
def list_groups(session: Session = Depends(get_session)):
    return [group_dto(g) for g in session.scalars(select(ReviewGroup).order_by(ReviewGroup.id))]


@router.get("/review-groups/{group_id}", response_model=GroupDTO, dependencies=[Depends(require_role("review"))])
def read_group(group_id: int, session: Session = Depends(get_session)):
    return group_dto(get_group(session, group_id))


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


@router.delete("/review-groups/{group_id}", dependencies=[Depends(require_role("admin"))])
def delete_group(group_id: int, reassign_to: int | None = Query(None, gt=0), session: Session = Depends(get_session)):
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


@router.put("/courses/{slug}/review-group", dependencies=[Depends(require_role("admin"))])
def assign_group(slug: str, body: GroupAssignment, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = session.scalar(select(Course).where(Course.slug == slug))
    if course is None:
        raise HTTPException(404, "asignatura desconocida")
    get_group(session, body.group_id)
    course.review_group_id = body.group_id
    session.commit()
    return {"course_slug": slug, "review_group_id": course.review_group_id}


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
        random.shuffle(options)
        correct_id = next(str(i) for i, (_, correct) in enumerate(options) if correct)
        questions.append(DueQuestion(id=candidate.question.id, course_slug=candidate.course.slug,
            group_id=candidate.course.review_group_id, statement=payload["statement"],
            options=[Option(id=str(i), text=value) for i, (value, _) in enumerate(options)],
            correct_option_id=correct_id, explanation=payload.get("explanation", ""),
            due=candidate.state.due.replace(tzinfo=timezone.utc) if candidate.state.due else None,
            is_new=candidate.is_new, retrievability=candidate.retrievability))
    return DueResponse(questions=questions, **plan)
