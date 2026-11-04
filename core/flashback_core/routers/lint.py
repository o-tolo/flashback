"""Consulta el lint guardado y analiza Markdown sin persistirlo."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_session, get_settings
from ..errors import ApiError
from ..models import Document
from ..security import require_role
from ..services.lint import lint_markdown

router = APIRouter(tags=["lint"])


class LintRequest(BaseModel):
    markdown: str


@router.post("/lint", dependencies=[Depends(require_role("review"))])
def inspect_markdown(body: LintRequest, settings: Settings = Depends(get_settings)):
    return lint_markdown(body.markdown, settings)


@router.get("/documents/{document_id}/lint", dependencies=[Depends(require_role("review"))])
def document_lint(document_id: int, session: Session = Depends(get_session)):
    document = session.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise ApiError(404, "document_not_found", "Documento desconocido.")
    return document.lint_report
