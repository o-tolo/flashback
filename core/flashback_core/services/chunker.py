"""Parser y empaquetado de apuntes Markdown."""

from dataclasses import dataclass
import re

import yaml
from markdown_it import MarkdownIt

_md = MarkdownIt().enable("table")


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass
class Section:
    heading_path: str
    content: str
    parent_path: str = ""
    part: int = 1
    parts: int = 1
    title: str = ""
    heading: str = ""
    level: int = 0
    parent_id: int = -1
    has_children: bool = False


def frontmatter(markdown: str) -> tuple[dict, str, bool]:
    """Separa la cabecera YAML inicial sin interrumpir la ingesta si es inválida."""
    match = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", markdown, re.S)
    if not match:
        return {}, markdown, False
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        data = None
    return (data if isinstance(data, dict) else {}), markdown[match.end():], isinstance(data, dict)


def split_sections(markdown: str) -> list[Section]:
    """Devuelve cada encabezado y su cuerpo, incluidos los encabezados vacíos."""
    _, markdown, _ = frontmatter(markdown)
    tokens = _md.parse(markdown)
    lines = _source_lines(markdown)
    math_ranges = _display_math_ranges(lines, tokens)
    sections = []
    stack = []
    cursor = 0
    current = None
    for i, token in enumerate(tokens):
        if token.type != "heading_open" or token.level != 0 or token.map is None:
            continue
        start, end = token.map
        if any(a <= start < b for a, b in math_ranges):
            continue
        body = "".join(lines[cursor:start]).strip("\n")
        if current is not None:
            current.content = body
        elif body.strip():
            sections.append(Section("", body))
        level = int(token.tag[1])
        while stack and sections[stack[-1]].level >= level:
            stack.pop()
        parent_id = stack[-1] if stack else -1
        parent_path = sections[parent_id].heading_path if stack else ""
        title = tokens[i + 1].content.strip()
        path = f"{parent_path} > {title}" if parent_path else title
        if stack:
            sections[parent_id].has_children = True
        current = Section(path, "", parent_path, title=title,
                          heading="".join(lines[start:end]).strip("\n"),
                          level=level, parent_id=parent_id)
        sections.append(current)
        stack.append(len(sections) - 1)
        cursor = end
    body = "".join(lines[cursor:]).strip("\n")
    if current is not None:
        current.content = body
    elif body.strip():
        sections.append(Section("", body))
    return sections


def _source_lines(value: str) -> list[str]:
    parts = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [line + "\n" for line in parts[:-1]] + [parts[-1]]


## @brief Localiza bloques matemáticos multilínea para evitar cortes internos.
# @details Fuera de fence y code_block, abre un rango si la línea empieza por $$
# y lo contiene una sola vez, o por \[ sin terminar en \]. Una línea posterior
# que termina en el cierre completa el rango; si falta, lo extiende hasta el final.
# Las fórmulas cerradas en una sola línea no abren rangos.
# @param lines Líneas físicas normalizadas, alineadas con los mapas del parser.
# @param tokens Tokens del mismo Markdown, con los mapas de los bloques de código.
# @return Pares (inicio incluido, fin excluido) ordenados y medidos en líneas.
def _display_math_ranges(lines: list[str], tokens) -> list[tuple[int, int]]:
    """Localiza las fórmulas de bloque fuera de los bloques de código."""
    code = [token.map for token in tokens if token.type in ("fence", "code_block") and token.map]
    ranges = []
    opening = None
    closing = None
    for index, line in enumerate(lines):
        if any(start <= index < end for start, end in code):
            continue
        markers = re.finditer(r"(?<!\\)(?:\$\$|\\\[|\\\])", line)
        for marker in markers:
            value = marker.group()
            if opening is None and value in ("$$", r"\["):
                opening, closing = index, "$$" if value == "$$" else r"\]"
            elif opening is not None and value == closing:
                ranges.append((opening, index + 1))
                opening = closing = None
    if opening is not None:
        ranges.append((opening, len(lines)))
    return ranges


## @brief Divide el Markdown en bloques que el empaquetado mantendrá completos.
# @details Corta en los inicios de tokens de nivel cero, salvo los interiores
# de rangos matemáticos. Los bloques del parser mantienen juntos código y listas.
# @param content Cuerpo de la sección que se divide.
# @return Bloques consecutivos cuya unión reproduce el contenido con finales LF.
# @note Un bloque indivisible puede superar chunk_max_tokens.
def _markdown_blocks(content: str) -> list[str]:
    lines = _source_lines(content)
    tokens = _md.parse(content)
    math_ranges = _display_math_ranges(lines, tokens)
    # Reunimos en boundaries los extremos y los inicios de bloques permitidos.
    boundaries = {0, len(lines)}
    for token in tokens:
        if token.level == 0 and token.map is not None:
            start = token.map[0]
            if not any(begin < start < end for begin, end in math_ranges):
                boundaries.add(start)
    ordered = sorted(boundaries)
    return ["".join(lines[start:end]) for start, end in zip(ordered, ordered[1:])]


def pack_sections(sections: list[Section], settings) -> list[Section]:
    """Fusiona hojas hermanas y divide las secciones grandes por bloques."""
    groups = []
    i = 0
    while i < len(sections):
        section = sections[i]
        if not section.content.strip():
            i += 1
            continue
        group = [section]
        j = i + 1
        if section.level and not section.has_children:
            while j < len(sections):
                other = sections[j]
                if (other.has_children or not other.content.strip() or other.parent_id != section.parent_id
                        or other.level != section.level):
                    break
                combined = "\n\n".join(f"{s.heading}\n\n{s.content}" for s in [*group, other])
                current = section.content if len(group) == 1 else "\n\n".join(
                    f"{s.heading}\n\n{s.content}" for s in group)
                if estimate_tokens(current) >= settings.chunk_min_tokens or estimate_tokens(combined) > settings.chunk_max_tokens:
                    break
                group.append(other)
                j += 1
        groups.append(group)
        i = j

    # Segunda pasada: una hoja pequeña que no pudo fusionarse hacia delante (p. ej. porque la
    # siguiente hermana tiene hijos) se une a la hoja hermana anterior si ambas caben en el máximo.
    def leaf(group):
        return all(m.level and not m.has_children for m in group)

    def size(group):
        return estimate_tokens("\n\n".join(f"{m.heading}\n\n{m.content}" for m in group))

    merged = []
    for group in groups:
        if (merged and leaf(group) and leaf(merged[-1]) and size(group) < settings.chunk_min_tokens
                and group[0].parent_id == merged[-1][0].parent_id and group[0].level == merged[-1][0].level
                and size(merged[-1] + group) <= settings.chunk_max_tokens):
            merged[-1] = merged[-1] + group
        else:
            merged.append(group)
    # Tercera pasada: la introducción diminuta de un padre se une a su primera hoja si caben juntas
    # (la ruta del fragmento pasa a ser la del padre, que ya viaja en la de sus descendientes).
    absorbed = []
    for index, group in enumerate(merged):
        nxt = merged[index + 1] if index + 1 < len(merged) else None
        if (len(group) == 1 and group[0].has_children and group[0].level and nxt is not None
                and size(group) < settings.chunk_min_tokens and leaf(nxt)
                and nxt[0].parent_path == group[0].heading_path
                and size(group + nxt) <= settings.chunk_max_tokens):
            merged[index + 1] = group + nxt
            continue
        absorbed.append(group)
    groups = []
    for group in absorbed:
        if len(group) > 1:
            content = "\n\n".join(f"{m.heading}\n\n{m.content}" for m in group)
            path = group[1].parent_path if group[0].has_children else group[0].parent_path
            groups.append(Section(path, content, path))
        else:
            groups.append(group[0])

    packed = []
    for section in groups:
        if estimate_tokens(section.content) <= settings.chunk_max_tokens:
            packed.append(section)
            continue
        parts = []
        current = ""
        blocks = []
        for block in _markdown_blocks(section.content):
            parsed = _md.parse(block)
            protected = (any(token.type in ("fence", "code_block", "table_open") for token in parsed)
                         or _display_math_ranges(_source_lines(block), parsed))
            if estimate_tokens(block) > settings.chunk_max_tokens and not protected:
                # Dividimos prosa o listas largas por líneas, sin cortar su texto.
                for line in _source_lines(block):
                    while estimate_tokens(line) > settings.chunk_max_tokens:
                        limit = max(1, settings.chunk_max_tokens * 4)
                        cut = line.rfind(" ", 0, limit + 1)
                        cut = cut + 1 if cut > 0 else limit
                        blocks.append(line[:cut])
                        line = line[cut:]
                    if line:
                        blocks.append(line)
            else:
                blocks.append(block)
        for block in blocks:
            if current.strip() and estimate_tokens(current + block) > settings.chunk_max_tokens:
                parts.append(current.strip("\n"))
                current = block
            else:
                current += block
        if current.strip():
            parts.append(current.strip("\n"))
        packed.extend(Section(section.heading_path, content, section.parent_path, index, len(parts))
                      for index, content in enumerate(parts, 1))
    return packed


def chunk_markdown(markdown: str, settings) -> list[Section]:
    return pack_sections(split_sections(markdown), settings)
