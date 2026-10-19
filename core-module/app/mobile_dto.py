"""DTO públicos del protocolo Core–Mobile v1."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel


class MCQPayload(BaseModel):
    statement: str
    answer: str
    distractors: list[str]
    explanation: str


class StateDTO(BaseModel):
    stability: float
    difficulty: float
    due: datetime | None
    state: Literal["new", "learning", "review", "relearning"]
    reps: int
    lapses: int
    last_review: datetime | None


class CourseDTO(BaseModel):
    id: int
    slug: str
    name: str
    description: str
    review_group_id: int
    tags: list[str]
    created_at: datetime
    updated_at: datetime


class GroupDTO(BaseModel):
    id: int
    name: str
    weight: float
    enabled: bool
    created_at: datetime
    updated_at: datetime


class QuestionDTO(BaseModel):
    id: str
    course_id: int
    type: Literal["mcq"]
    payload: MCQPayload
    status: Literal["active"]
    state: StateDTO


class SyncRecord(BaseModel):
    entity: Literal["course", "review_group", "question"]
    id: str
    revision: int
    deleted: bool
    data: CourseDTO | GroupDTO | QuestionDTO | None


class PlanningParameters(BaseModel):
    scheduler_version: str
    weights: list[float]
    desired_retention: float
    user_timezone: str
    new_questions_per_day: int
    daily_question_budget: int
    daily_review_goal: int
    distractors_shown: int
    selection_version: str
    offline_rescheduling: Literal[False]


class DailyUsageDTO(BaseModel):
    local_date: date
    reviews_today: int
    new_answered_today: int
    daily_budget_remaining: int
    new_budget_remaining: int


class SyncPage(BaseModel):
    protocol_version: Literal[1] = 1
    records: list[SyncRecord]
    next_cursor: str
    has_more: bool
    changes_cursor: str | None = None
    parameters: PlanningParameters
    daily_usage: DailyUsageDTO
    generated_at: datetime
