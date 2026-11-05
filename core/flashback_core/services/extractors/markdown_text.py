"""Lectura de Markdown y texto sin alterar su contenido."""
from . import ExtractionResult


class MarkdownTextExtractor:
    name = "markdown_text"
    version = "1"
    media_types = ("text/markdown", "text/plain")

    def extract(self, path):
        data = path.read_bytes()
        warnings = []
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("latin-1")
            warnings.append("El archivo se ha interpretado como Latin-1.")
        return ExtractionResult(content.replace("\r\n", "\n").replace("\r", "\n"), warnings, [], "ok")
