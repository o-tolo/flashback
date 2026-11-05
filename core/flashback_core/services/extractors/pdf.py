"""Extracción PDF con capa de texto mediante pdfplumber."""
from collections import Counter
import re

import pdfplumber
from . import ExtractionResult, PageSpan


class PDFExtractor:
    name = "pdfplumber"
    version = "1"
    media_types = ("application/pdf",)

    def __init__(self, min_chars=100):
        self.min_chars = min_chars

    def extract(self, path):
        with pdfplumber.open(path) as pdf:
            page_lines = []
            size_counts = Counter()
            for page in pdf.pages:
                lines = page.extract_text_lines()
                for line in lines:
                    for char in line["chars"]:
                        if char["text"].strip():
                            size_counts[round(char["size"], 1)] += 1
                tables = page.find_tables()
                entries = [(line["top"], line["text"], line["chars"]) for line in lines
                           if not any(table.bbox[1] <= line["top"] < table.bbox[3] for table in tables)]
                for table in tables:
                    rows = table.extract()
                    if not rows:
                        continue
                    width = max(len(row) for row in rows)
                    def row_text(row):
                        cells = [(cell or "").replace("\n", " ").replace("|", r"\|") for cell in row]
                        return "| " + " | ".join(cells + [""] * (width - len(cells))) + " |"
                    content = [row_text(rows[0]), "| " + " | ".join(["---"] * width) + " |"]
                    content.extend(row_text(row) for row in rows[1:])
                    entries.append((table.bbox[1], "\n\n" + "\n".join(content) + "\n", []))
                page_lines.append(sorted(entries, key=lambda entry: entry[0]))
        body_size = size_counts.most_common(1)[0][0] if size_counts else 0
        heading_sizes = sorted({round(char["size"], 1) for page in page_lines for _, line, chars in page
                                if len(line) < 120 for char in chars if char["size"] >= body_size * 1.2}, reverse=True)
        lines = []
        for page in page_lines:
            rendered = []
            for _, line, chars in page:
                sizes = [round(char["size"], 1) for char in chars if char["text"].strip()]
                size = max(set(sizes), key=sizes.count) if sizes else 0
                if size in heading_sizes and len(line) < 120 and not re.search(r"[.!?;:]$", line.strip()):
                    line = "#" * min(6, heading_sizes.index(size) + 1) + " " + line
                rendered.append(line)
            lines.append(rendered)
        pages = ["\n".join(page) for page in lines]
        sparse = sum(len(re.sub(r"\s", "", page)) < self.min_chars for page in pages)
        if not pages or sparse > len(pages) / 2:
            return ExtractionResult("", ["no_text_layer: El PDF no tiene una capa de texto suficiente; no se admite OCR."], [], "rejected")
        warnings = [f"{sparse} páginas sin texto suficiente."] if sparse else []
        # Buscamos líneas repetidas en los márgenes, normalizando la numeración de página.
        def key(line):
            return re.sub(r"\d+", "#", line.strip()).casefold()
        counts = Counter()
        for page in lines:
            counts.update({key(line) for line in (page[:2] + page[-2:]) if line.strip()})
        repeated = {k for k, n in counts.items() if len(pages) > 1 and n > len(pages) / 2}
        cleaned = []
        for page in lines:
            clean = [line for i, line in enumerate(page) if not ((i < 2 or i >= len(page)-2) and key(line) in repeated)]
            text = "\n".join(clean).strip()
            text = re.sub(r"(?<=\w)-\n(?=\w)", "", text)
            cleaned.append(text)
        markdown = ""
        spans = []
        for i, content in enumerate(cleaned, 1):
            if not content:
                spans.append(PageSpan(i, len(markdown), len(markdown)))
                continue
            if markdown:
                # Continuamos la frase que cruza una página, respetando los párrafos terminados.
                if markdown.endswith("-") and content[0].isalnum():
                    markdown = markdown[:-1]
                    spans[-1].end = len(markdown)
                elif not content.startswith(("#", "|")) and not re.search(r"[.!?:;|]\s*$", markdown):
                    markdown += " "
                else:
                    markdown += "\n\n"
            start = len(markdown)
            markdown += content
            spans.append(PageSpan(i, start, len(markdown)))
        return ExtractionResult(markdown, warnings, spans, "ok")
