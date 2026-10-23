## @file paths.py
# @brief Validación de identificadores y confinamiento de rutas portables al almacén de datos.

"""Rutas relativas portables y confinadas al DATA_DIR resuelto."""

import re
from pathlib import Path, PurePosixPath


## @brief Representa una ruta o identificador de almacenamiento rechazado.
# @details Hereda de ValueError y el handler global del Core lo traduce a HTTP 422 para corregir la entrada.
class UnsafePathError(ValueError):
    pass


## @brief Comprueba que un slug puede usarse como único componente de carpeta.
# @details Admite letras Unicode, dígitos, guion y guion bajo hasta 80 caracteres; rechaza guion inicial,
# separadores y tipos no textuales.
# @param value Slug sin rutas ni componentes adicionales recibido de la API o del filesystem.
# @return El mismo slug cuando es válido.
# @exception UnsafePathError si el valor no cumple el formato permitido.
def validate_slug(value: str) -> str:
    # El slug forma un único componente de carpeta: admite Unicode sin separadores ni guion inicial.
    if not isinstance(value, str) or not re.fullmatch(r"[\w-]{1,80}", value, flags=re.UNICODE) or value.startswith("-"):
        raise UnsafePathError("slug inválido: usa letras, números, guion o guion bajo")
    return value


## @brief Valida una ruta relativa en formato POSIX sin componentes ambiguos.
# @details Excluye absolutos, drives con dos puntos, barras inversas, caracteres de control y componentes
# vacíos, punto o doble punto. No normaliza una ruta inválida para hacerla aceptable.
# @param value Ruta textual de hasta 512 caracteres relativa al directorio que la contiene.
# @return Cadena relativa original validada.
# @exception UnsafePathError si el formato o longitud no son admisibles.
def validate_relative(value: str) -> str:
    # El formato POSIX se conserva al mover DATA_DIR; se rechazan drives, traversal y componentes ambiguos.
    if (not isinstance(value, str) or not value or len(value) > 512 or "\\" in value
            or ":" in value or any(ord(c) < 32 for c in value)
            or PurePosixPath(value).is_absolute() or any(p in ("", ".", "..") for p in value.split("/"))):
        raise UnsafePathError("ruta relativa inválida")
    return value


## @brief Resuelve un destino confinado al DATA_DIR real de esta instancia.
# @details root es la raíz resuelta, lexical conserva los componentes para detectar symlinks y target es el
# destino final. Revisa pertenencia antes y después de resolve y rechaza symlinks internos aunque apunten
# dentro del almacén.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param parts Componentes de ruta internos que se unen bajo DATA_DIR.
# @return Path absoluto validado, sin crear el archivo ni sus carpetas.
# @exception UnsafePathError si el destino escapa de DATA_DIR o contiene symlinks internos.
def data_path(settings, *parts) -> Path:
    # root fija el DATA_DIR real; lexical permite inspeccionar symlinks antes de resolver el destino target.
    # Se verifica pertenencia antes y después de resolve para impedir que un componente escape del almacén.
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
# @details Valida slug y relative antes de usar data_path; además del confinamiento global comprueba que el
# destino pertenece a DATA_DIR/courses/slug.
# @param settings Configuración de esta instancia: almacenamiento, límites y política de generación o repaso.
# @param slug Identificador legible e inmutable de la asignatura en API y filesystem.
# @param relative Ruta POSIX opcional relativa al curso; vacía devuelve la carpeta raíz del curso.
# @return Path absoluto dentro del curso solicitado.
# @exception UnsafePathError si el identificador, la ruta o su confinamiento no son válidos.
def course_path(settings, slug, relative="") -> Path:
    # Además del límite global de DATA_DIR, target debe pertenecer a la carpeta de esta asignatura concreta.
    validate_slug(slug)
    if relative:
        validate_relative(relative)
    root = data_path(settings, "courses", slug)
    target = data_path(settings, "courses", slug, relative)
    if not target.is_relative_to(root):
        raise UnsafePathError("ruta fuera de la asignatura")
    return target
