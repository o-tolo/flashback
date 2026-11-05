"""Contrato y registro de extractores deterministas."""
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


@dataclass
class PageSpan:
    page: int
    start: int
    end: int


@dataclass
class ExtractionResult:
    markdown: str
    warnings: list[str]
    pages: list[PageSpan]
    status: Literal["ok", "rejected"]


class Extractor(Protocol):
    name: str
    version: str
    media_types: tuple[str, ...]

    def extract(self, path: Path) -> ExtractionResult: ...


def extractor_for(filename: str, settings):
    from ...errors import ApiError
    from .markdown_text import MarkdownTextExtractor
    from .pdf import PDFExtractor
    suffix = Path(filename).suffix.lower()
    registry = {
        ".md": ("text/markdown", MarkdownTextExtractor),
        ".txt": ("text/plain", MarkdownTextExtractor),
        ".pdf": ("application/pdf", lambda: PDFExtractor(settings.pdf_min_text_chars_per_page)),
    }
    if suffix not in registry:
        raise ApiError(415, "unsupported_media", "Formato no admitido. Usa archivos .md, .txt o .pdf.")
    media_type, factory = registry[suffix]
    return factory(), media_type, suffix
