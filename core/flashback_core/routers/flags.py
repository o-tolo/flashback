"""Marcas de revisión desde la app (N22, C4): `POST /flags`, idempotente por UUID de cliente.

La marca oculta la pregunta (estado `flagged`, tombstone en la réplica). Una segunda
marca tras un rechazo del revisor la retira directamente. La revisión en lotes de
`FLAG_BATCH_SIZE` (`verify_flagged`) llega en H7: aquí solo se registran las marcas.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..db import begin_write
from ..deps import get_session
from ..models import Question, QuestionFlag
from ..security import require_role

router = APIRouter(tags=["flags"], dependencies=[Depends(require_role("review"))])


class FlagItem(BaseModel):
    id: str
    question_id: str
    flagged_at: datetime

    @field_validator("id", "question_id")
    @classmethod
    def valid_uuid(cls, value):
        return str(UUID(value))


class FlagOutcome(BaseModel):
    id: str
    status: str  # recorded | duplicate | unknown_question | conflict
    acknowledged: bool = True
    question_status: str | None = None


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


@router.post("/flags", response_model=FlagOutcome)
def post_flag(body: FlagItem, request: Request, session: Session = Depends(get_session)):
    begin_write(session)
    when = _naive_utc(body.flagged_at)
    existing = session.get(QuestionFlag, body.id)
    if existing is not None:
        same = existing.question_id == body.question_id and existing.flagged_at == when
        session.rollback()
        return FlagOutcome(id=body.id, status="duplicate" if same else "conflict", acknowledged=same)
    question = session.get(Question, body.question_id)
    if question is None:
        session.rollback()
        return FlagOutcome(id=body.id, status="unknown_question")
    flag = QuestionFlag(id=body.id, question_id=question.id, flagged_at=when,
                        device_id=getattr(request.state, "device_role", ""), status="pending")
    session.add(flag)
    if question.status == "active":
        if question.flag_rejections > 0:  # la segunda marca gana
            question.status, flag.status = "retired", "accepted"
        else:
            question.status = "flagged"
    session.commit()
    return FlagOutcome(id=body.id, status="recorded", question_status=question.status)
