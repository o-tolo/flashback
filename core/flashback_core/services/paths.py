## @file paths.py
# @brief Validación de identificadores y confinamiento de rutas portables al almacén de datos.

"""Rutas relativas portables y confinadas al DATA_DIR resuelto."""

import re
from pathlib import Path, PurePosixPath


## @brief Representa una ruta o identificador de almacenamiento rechazado.
# @details El handler global del Core lo convierte en HTTP 422.
class UnsafePathError(ValueError):
    pass


## @brief Comprueba que un slug puede usarse como único componente de carpeta.
# @details Admite letras Unicode, dígitos, guion y guion bajo, hasta 80 caracteres y sin guion inicial.
# @param value Slug sin rutas ni componentes adicionales recibido de la API o del filesystem.
# @return El mismo slug cuando es válido.
# @exception UnsafePathError si el valor no cumple el formato permitido.
def validate_slug(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,80}", value, flags=re.UNICODE) or value.startswith("-"):
        raise UnsafePathError("slug inválido: usa letras, números, guion o guion bajo")
    return value


## @brief Valida una ruta relativa en formato POSIX sin componentes ambiguos.
# @details Rechaza rutas absolutas, drives, barras inversas, controles y componentes vacíos, `.` o `..`.
# @param value Ruta textual de hasta 512 caracteres relativa al directorio que la contiene.
# @return Cadena relativa original validada.
# @exception UnsafePathError si el formato o longitud no son admisibles.
def validate_relative(value: str) -> str:
    if (not isinstance(value, str) or not value or len(value) > 512 or "\\" in value
            or ":" in value or any(ord(c) < 32 for c in value)
            or PurePosixPath(value).is_absolute() or any(p in ("", ".", "..") for p in value.split("/"))):
        raise UnsafePathError("ruta relativa inválida")
    return value


## @brief Resuelve un destino confinado al DATA_DIR real de esta instancia.
# @details Resuelve DATA_DIR, rechaza symlinks internos y comprueba que el destino permanece bajo la raíz
# antes y después de resolve.
# @param settings Configuración que aporta la raíz DATA_DIR.
# @param parts Componentes de ruta internos que se unen bajo DATA_DIR.
# @return Path absoluto validado, sin crear el archivo ni sus carpetas.
# @exception UnsafePathError si el destino escapa de DATA_DIR o contiene symlinks internos.
def data_path(settings, *parts) -> Path:
    # Resolvemos root y recorremos los componentes de lexical para rechazar symlinks internos.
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


## @brief Resuelve una ruta limitada a la carpeta de una asignatura concreta.
# @details Valida slug y relative y comprueba que el destino pertenece a DATA_DIR/courses/slug.
# @param settings Configuración que aporta DATA_DIR para localizar la carpeta del curso.
# @param slug Identificador legible e inmutable de la asignatura en API y filesystem.
# @param relative Ruta POSIX opcional relativa al curso; vacía devuelve la carpeta raíz del curso.
# @return Path absoluto dentro del curso solicitado.
# @exception UnsafePathError si el identificador, la ruta o su confinamiento no son válidos.
def course_path(settings, slug, relative="") -> Path:
    # Comprobamos que target pertenece a la carpeta del curso, además de estar dentro de DATA_DIR.
    validate_slug(slug)
    if relative:
        validate_relative(relative)
    root = data_path(settings, "courses", slug)
    target = data_path(settings, "courses", slug, relative)
    if not target.is_relative_to(root):
        raise UnsafePathError("ruta fuera de la asignatura")
    return target
