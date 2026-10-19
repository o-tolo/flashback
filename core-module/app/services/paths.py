"""Rutas relativas portables y confinadas al DATA_DIR resuelto."""

import re
from pathlib import Path, PurePosixPath


class UnsafePathError(ValueError):
    pass


def validate_slug(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,80}", value, flags=re.UNICODE) or value.startswith("-"):
        raise UnsafePathError("slug inválido: usa letras, números, guion o guion bajo")
    return value


def validate_relative(value: str) -> str:
    if (not isinstance(value, str) or not value or len(value) > 512 or "\\" in value
            or ":" in value or any(ord(c) < 32 for c in value)
            or PurePosixPath(value).is_absolute() or any(p in ("", ".", "..") for p in value.split("/"))):
        raise UnsafePathError("ruta relativa inválida")
    return value


def data_path(settings, *parts) -> Path:
    root = settings.data_dir.resolve()
    lexical = root.joinpath(*parts)
    if not lexical.is_relative_to(root):
        raise UnsafePathError("ruta fuera de DATA_DIR")
    current = lexical
    while current != root:
        if current.is_symlink():
            raise UnsafePathError("no se admiten enlaces simbólicos dentro de DATA_DIR")
        current = current.parent
    target = lexical.resolve()
    if not target.is_relative_to(root):
        raise UnsafePathError("ruta fuera de DATA_DIR")
    return target


def course_path(settings, slug, relative="") -> Path:
    validate_slug(slug)
    if relative:
        validate_relative(relative)
    root = data_path(settings, "courses", slug)
    target = data_path(settings, "courses", slug, relative)
    if not target.is_relative_to(root):
        raise UnsafePathError("ruta fuera de la asignatura")
    return target
