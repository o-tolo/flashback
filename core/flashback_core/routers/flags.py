"""Marcas de revisión desde la app (N22, C4): `POST /flags`, idempotente por UUID de cliente.

La marca oculta la pregunta (estado `flagged`, tombstone en la réplica). Una segunda
marca tras un rechazo del revisor la retira directamente; las demás se agrupan para revisión.
"""

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import begin_write
from ..deps import get_session, get_settings
from ..models import Job, Question, QuestionFlag, Verification
from ..security import require_role
from ..services.flag_review import force_flag_batch, maybe_flag_batch

router = APIRouter(tags=["flags"], dependencies=[Depends(require_role("review"))])
admin_router = APIRouter(prefix="/admin/flags", tags=["flags"], dependencies=[Depends(require_role("admin"))])


class FlagItem(BaseModel):
    id: str
    question_id: str
    flagged_at: datetime
    kind: Literal["wrong", "explanation"] = "wrong"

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
def post_flag(body: FlagItem, request: Request, session: Session = Depends(get_session),
              settings=Depends(get_settings)):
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
    flag = QuestionFlag(id=body.id, question_id=question.id, flagged_at=when, kind=body.kind,
                        device_id=getattr(request.state, "device_role", ""), status="pending")
    session.add(flag)
    if body.kind == "explanation":
        # Pide una explicación mejor: la pregunta sigue activa y no pasa por el revisor de marcas erróneas.
        from ..services.explanations import IMPROVABLE, enqueue_explanation_improvement
        if question.status in IMPROVABLE:
            enqueue_explanation_improvement(session, question, settings, settings.priority_manual)
        session.commit()
        return FlagOutcome(id=body.id, status="recorded", question_status=question.status)
    if question.status == "flagged":
        prior = session.scalar(select(QuestionFlag).where(QuestionFlag.question_id == question.id,
            QuestionFlag.status == "accepted", QuestionFlag.batch_job_id.is_not(None)).order_by(QuestionFlag.flagged_at.desc()))
        fix = session.scalar(select(Job).where(Job.type == "fix_question", Job.parent_job_id == prior.batch_job_id,
            Job.invalidated_at.is_(None)).order_by(Job.id.desc())) if prior is not None else None
        verify = session.scalar(select(Job).where(Job.type == "verify_questions", Job.parent_job_id == fix.id,
            Job.status.in_(("pending", "claimed", "failed")), Job.invalidated_at.is_(None))) if fix is not None else None
        if prior is not None and fix is not None and (fix.status in ("pending", "claimed", "failed") or verify is not None):
            verdict = session.scalar(select(Verification).where(Verification.target_kind == "flag",
                Verification.target_id == prior.id, Verification.user_right.is_(True)).order_by(Verification.id.desc()))
            if verdict is not None:
                flag.status, flag.batch_job_id = "accepted", prior.batch_job_id
                session.add(Verification(target_kind="flag", target_id=flag.id, verdict=verdict.verdict,
                    category=verdict.category, user_right=True, reviewer=verdict.reviewer,
                    run_id=verdict.run_id, job_id=verdict.job_id))
    if question.status == "active":
        if question.flag_rejections > 0:  # la segunda marca gana
            question.status, flag.status = "retired", "accepted"
        else:
            question.status = "flagged"
        from ..services.questions import question_document
        from ..services.projection import project_document_questions
        document = question_document(session, question)
        if document is not None:
            project_document_questions(session, document, settings)
    maybe_flag_batch(session, settings)
    session.commit()
    return FlagOutcome(id=body.id, status="recorded", question_status=question.status)


@admin_router.post("/review-now")
def review_now(session: Session = Depends(get_session), settings=Depends(get_settings)):
    begin_write(session)
    job = force_flag_batch(session, settings)
    session.commit()
    return {"job_id": job.id if job else None}
