"""Comprobaciones deterministas del estándar de apuntes."""

import re
from collections import Counter

from .chunker import _markdown_blocks, _md, estimate_tokens, frontmatter, pack_sections, split_sections


def lint_markdown(text, settings):
    """Devuelve los avisos por sección y el estado global del apunte."""
    metadata, body, valid_header = frontmatter(text)
    sections = split_sections(text)
    report = [{"heading_path": section.heading_path, "tokens": estimate_tokens(section.content), "issues": []}
              for section in sections]
    if not report:
        report.append({"heading_path": "", "tokens": 0, "issues": []})

    def add(index, rule, severity, message):
        issue = {"id": rule, "severity": severity, "message": message}
        if issue not in report[index]["issues"]:
            report[index]["issues"].append(issue)

    if (not valid_header or not isinstance(metadata.get("title"), str) or not metadata["title"].strip()
            or not isinstance(metadata.get("language"), str) or not metadata["language"].strip()):
        add(0, "L01", "error", "Falta la cabecera YAML, el título o el idioma.")
    h1_count = 0
    previous_level = 0
    siblings = Counter((s.parent_id, s.title.casefold()) for s in sections if s.level)
    lang = metadata.get("language", "es")
    lang = lang if isinstance(lang, str) else "es"
    for i, section in enumerate(sections):
        if section.level:
            h1_count += section.level == 1
            if h1_count > 1 and section.level == 1 or section.level > previous_level + 1:
                add(i, "L02", "error", "Jerarquía de encabezados inválida.")
            previous_level = section.level
        tokens = estimate_tokens(section.content)
        if not section.has_children and section.content.strip() and tokens > settings.chunk_max_tokens:
            # Solo un aviso: la ingesta parte sola las hojas largas en varios fragmentos (ver pack_sections).
            add(i, "L03", "warn", "La hoja supera el tamaño máximo y se trocea en varios fragmentos.")
        if section.level and not section.has_children and not section.content.strip():
            add(i, "L05", "error", "El encabezado no tiene cuerpo ni hijos.")
        lower = section.content.casefold()
        if any(pattern.casefold() in lower for pattern in settings.lint_relative_refs.get(lang, [])):
            add(i, "L06", "warn", "La sección contiene una referencia relativa.")
        parsed = _md.parse(section.content)
        if "![" in section.content or any(token.type in ("html_block", "html_inline") or
                any(child.type == "html_inline" for child in (token.children or [])) for token in parsed):
            add(i, "L07", "error", "La sección contiene imágenes o HTML.")
        if section.level and (section.title.casefold() in {x.casefold() for x in settings.lint_generic_titles}
                              or siblings[(section.parent_id, section.title.casefold())] > 1):
            add(i, "L08", "warn", "El título es genérico o está repetido entre hermanos.")
        if section.content.strip() and len(re.findall(r"\b\w+\b", section.content, re.UNICODE)) < settings.lint_min_words:
            add(i, "L09", "warn", "La sección tiene pocas palabras.")
        for block in _markdown_blocks(section.content):
            block_tokens = _md.parse(block)
            indivisible = (block.lstrip().startswith(("$$", "\\[")) or any(
                token.type in ("fence", "code_block", "table_open") for token in block_tokens))
            if indivisible and estimate_tokens(block) > settings.chunk_max_tokens:
                add(i, "L10", "warn", "Un bloque indivisible supera el tamaño máximo.")
        if any(pattern.casefold() in lower for pattern in settings.lint_metadiscourse):
            add(i, "L11", "warn", "La sección contiene metadiscurso.")
        # Excluimos el código y los dólares escapados antes de contar delimitadores.
        lines = section.content.splitlines(keepends=True)
        for token in reversed(parsed):
            if token.type in ("fence", "code_block") and token.map:
                lines[token.map[0]:token.map[1]] = ["" for _ in lines[token.map[0]:token.map[1]]]
        math = re.sub(r"`+[^`]*`+", "", "".join(lines))
        delimiters = re.findall(r"(?<!\\)(?:\$\$|\$)", math)
        if delimiters.count("$$") % 2 or delimiters.count("$") % 2:
            add(i, "L12", "warn", "Hay delimitadores matemáticos sin pareja.")

    # Comprobamos el tamaño después de aplicar la misma fusión que usa la ingesta.
    for chunk in pack_sections(sections, settings):
        if chunk.parts == 1 and estimate_tokens(chunk.content) < settings.chunk_min_tokens:
            candidates = [i for i, section in enumerate(sections)
                          if not section.has_children and section.content.strip() and
                          (section.heading_path == chunk.heading_path or
                           section.parent_path == chunk.heading_path and section.heading in chunk.content)]
            if candidates:
                add(candidates[0], "L04", "warn", "El grupo de hojas no alcanza el tamaño mínimo.")
    issues = [issue for section in report for issue in section["issues"]]
    status = "error" if any(i["severity"] == "error" for i in issues) else "warn" if issues else "ok"
    return {"lint_status": status, "sections": report}
