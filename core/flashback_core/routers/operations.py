## @file operations.py
# @brief Actualiza asignaturas, etiquetas y estados de preguntas, y encola trabajos manuales.
# @note Las consultas admiten review/admin y las mutaciones requieren admin.
# El middleware responde 401 por token ausente o desconocido; require_role responde 403
# por rol insuficiente. FastAPI responde 422 por cuerpos o parámetros inválidos.
# Los manejadores globales traducen UnsafePathError a HTTP 422 y OSError no capturados a HTTP 503.
# get_session cierra la sesión y revierte las transacciones pendientes.
"""Operación administrativa y generación exclusivamente manual."""

from uuid import uuid4

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_scheduler, get_session, get_settings
from ..models import Document, Job, Question, Tag
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.embeddings import EmbeddingClient
from ..services.generation import generate_more
from ..services.paths import course_path, data_path
from ..services.projection import _atomic_write, project_document_questions
from ..services.stats import coverage
from .courses import CourseCreate, _get_course, _serialize_course

## @brief Agrupa las rutas bajo la etiqueta OpenAPI operations, sin prefijo común.
router = APIRouter(tags=["operations"])


## @brief Valida los metadatos y las etiquetas que reemplazan los de una asignatura.
# @note Omitir description o tags los sustituye por sus valores vacíos; el slug no es editable.
class CourseUpdate(BaseModel):
    ## @brief Nombre de 1 a 200 caracteres con alguno no blanco; la ruta recorta los espacios exteriores.
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    ## @brief Descripción de hasta 10000 caracteres; cadena vacía por defecto.
    description: str = Field(default="", max_length=10000)
    ## @brief Hasta 100 etiquetas de entrada; lista vacía por defecto.
    tags: list[str] = Field(default_factory=list, max_length=100)

    ## @brief Comprueba, recorta y deduplica las etiquetas con CourseCreate.valid_tags.
    # @param cls Clase que valida el campo.
    # @param values Cadenas del campo tags ya validadas por Pydantic.
    # @return Nueva lista de nombres recortados y únicos, en orden de primera aparición;
    # distingue mayúsculas.
    # @exception ValueError Si un nombre queda vacío tras strip o supera 120 caracteres antes del recorte.
    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        return CourseCreate.valid_tags(values)


## @brief Valida el nombre de una etiqueta para crearla o renombrarla.
# @note Las rutas recortan los espacios exteriores antes de guardar el nombre.
class TagWrite(BaseModel):
    ## @brief Nombre obligatorio de 1 a 120 caracteres con alguno no blanco; límite previo al recorte.
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Recupera una etiqueta por su ID.
# @param session Sesión del catálogo.
# @param tag_id Identificador entero de la etiqueta.
# @return Instancia ORM Tag correspondiente al ID.
# @exception HTTPException HTTP 404 si la etiqueta no existe.
def _tag(session, tag_id):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(404, "etiqueta desconocida")
    return tag


## @brief Confirma los cambios pendientes y traduce los errores de integridad a HTTP 409.
# @param session Sesión cuyos cambios se confirman juntos.
# @exception HTTPException HTTP 409 si commit lanza IntegrityError; revierte la transacción
# completa y comunica nombre ya existente, sin distinguir la causa de integridad.
def _commit_unique(session):
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre ya existente") from exc


## @brief Recupera una asignatura y un documento vigente que le pertenezca.
# @details Comprueba el catálogo, sin leer la fuente física ni comparar su hash.
# @param session Sesión con acceso a Course y Document.
# @param slug Identificador de la asignatura.
# @param document_id ID entero del documento solicitado.
# @return Tupla (course, document) de instancias ORM, con deleted_at igual a None.
# @exception HTTPException HTTP 404 si falta la asignatura o el documento no existe,
# pertenece a otra asignatura o tiene baja lógica.
# @exception UnsafePathError Si el slug es inválido.
def _document(session, slug, document_id):
    course = _get_course(session, slug)
    document = session.get(Document, document_id)
    if document is None or document.course_id != course.id or document.deleted_at is not None:
        raise HTTPException(404, "documento vigente no encontrado en la asignatura")
    return course, document


## @brief Reemplaza nombre, descripción y etiquetas de una asignatura y actualiza course.yaml.
# @details Usa BEGIN IMMEDIATE, recorta el nombre y conserva la descripción recibida.
# Reutiliza etiquetas por nombre y crea las ausentes; las que quedan sin asociaciones se conservan.
# Escribe name y description en course.yaml mediante reemplazo atómico antes del commit de SQLite.
# @param slug Identificador de la asignatura.
# @param body Metadatos de reemplazo; description y tags omitidos toman sus valores vacíos.
# @param session Sesión que bloquea y confirma los metadatos y sus asociaciones.
# @param settings Configuración de data_dir para localizar course.yaml.
# @return Metadatos actualizados, serializados por _serialize_course.
# @exception HTTPException HTTP 404 si la asignatura no existe.
# @exception UnsafePathError Si el slug o la ruta del YAML no son seguros.
# @exception OSError Si falla la escritura del YAML.
# @note PUT /courses/{slug}; rol admin. El YAML escrito permanece si falla el commit de SQLite.
@router.put("/courses/{slug}", dependencies=[Depends(require_role("admin"))])
def update_course(slug: str, body: CourseUpdate, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    course.name, course.description = body.name.strip(), body.description
    course.tags = []
    for name in body.tags:
        course.tags.append(session.scalar(select(Tag).where(Tag.name == name)) or Tag(name=name))
    _atomic_write(course_path(settings, slug, "course.yaml"), yaml.safe_dump(
        {"name": course.name, "description": course.description}, allow_unicode=True))
    session.commit()
    return _serialize_course(course)


## @brief Elimina una asignatura vacía y archiva su carpeta si existe.
# @details Usa BEGIN IMMEDIATE y rechaza cualquier Document, Question, Job o GeneratedArtifact
# asociado, aunque sea histórico. Solo admite course.yaml en la raíz y subdirectorios vacíos;
# rechaza enlaces simbólicos. Mueve la carpeta a archive/courses/<slug>-<uuid> antes del commit.
# @param slug Identificador de la asignatura que se elimina.
# @param session Sesión que bloquea, comprueba y confirma el borrado del catálogo.
# @param settings Configuración de data_dir para resolver las rutas original y de archivo.
# @return Diccionario con deleted igual al slug y archived como ruta relativa a data_dir,
# o None si no había carpeta.
# @exception HTTPException HTTP 404 si falta la asignatura; 409 si tiene datos asociados,
# archivos adicionales o enlaces simbólicos dentro de su carpeta.
# @exception UnsafePathError Si alguna ruta no es segura.
# @exception OSError Si falla la inspección, el traslado o la restauración de la carpeta.
# @note DELETE /courses/{slug}; rol admin. Archivar fuera de courses impide que rescan la recree.
# Si falla el commit, revierte SQLite e intenta restaurar la carpeta; el disco y SQLite no son atómicos.
@router.delete("/courses/{slug}", dependencies=[Depends(require_role("admin"))])
def delete_course(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    for model in (Document, Question, Job):
        if session.scalar(select(model.id).where(model.course_id == course.id).limit(1)) is not None:
            raise HTTPException(409, "la asignatura contiene datos; no se elimina su historial")
    root = course_path(settings, slug)
    if root.exists() and any(p.is_symlink() or (p.is_file() and p != root / "course.yaml") for p in root.rglob("*")):
        raise HTTPException(409, "la asignatura contiene archivos sin indexar")
    archived = data_path(settings, "archive", "courses", f"{slug}-{uuid4()}")
    if root.exists():
        archived.parent.mkdir(parents=True, exist_ok=True)
        root.rename(archived)
    session.delete(course)
    try:
        session.commit()
    except Exception:
        session.rollback()
        # Restauramos la carpeta solo si sigue archivada y la ruta original está libre.
        if archived.exists() and not root.exists():
            archived.rename(root)
        raise
    return {"deleted": slug, "archived": str(archived.relative_to(settings.data_dir.resolve())) if archived.exists() else None}


## @brief Recupera todas las etiquetas ordenadas por nombre, incluidas las que no tienen asignaturas.
# @param session Sesión del catálogo.
# @return Diccionario con tags, lista de objetos con id entero y name, vacía si no hay etiquetas.
# @note GET /tags; roles review y admin; sin paginación.
@router.get("/tags", dependencies=[Depends(require_role("review"))])
def list_tags(session: Session = Depends(get_session)):
    return {"tags": [{"id": t.id, "name": t.name} for t in session.scalars(select(Tag).order_by(Tag.name))]}


## @brief Recupera el ID y el nombre de una etiqueta.
# @param tag_id Identificador entero de la etiqueta.
# @param session Sesión del catálogo.
# @return Diccionario con id y name de la etiqueta encontrada.
# @exception HTTPException HTTP 404 si la etiqueta no existe.
# @note GET /tags/{tag_id}; roles review y admin.
@router.get("/tags/{tag_id}", dependencies=[Depends(require_role("review"))])
def read_tag(tag_id: int, session: Session = Depends(get_session)):
    tag = _tag(session, tag_id)
    return {"id": tag.id, "name": tag.name}


## @brief Inserta una etiqueta global con el nombre recortado.
# @details Guarda la etiqueta sin asociarla a asignaturas y confirma mediante _commit_unique.
# @param body Nombre validado por TagWrite, antes de aplicar strip.
# @param session Sesión donde se añade y confirma la etiqueta.
# @return Diccionario con el id asignado y name recortado.
# @exception HTTPException HTTP 409 si falla la integridad al confirmar, por ejemplo por nombre repetido.
# @note POST /tags; rol admin; HTTP 201.
@router.post("/tags", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_tag(body: TagWrite, session: Session = Depends(get_session)):
    tag = Tag(name=body.name.strip())
    session.add(tag)
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


## @brief Renombra una etiqueta conservando su ID y sus asociaciones.
# @details Usa BEGIN IMMEDIATE y confirma el nombre recortado mediante _commit_unique.
# @param tag_id Identificador entero de la etiqueta.
# @param body Nuevo nombre validado por TagWrite, antes de aplicar strip.
# @param session Sesión que bloquea y confirma el cambio de nombre.
# @return Diccionario con el mismo id y el nuevo name recortado.
# @exception HTTPException HTTP 404 si falta la etiqueta; 409 si falla la integridad al confirmar.
# @note PUT /tags/{tag_id}; rol admin.
@router.put("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def update_tag(tag_id: int, body: TagWrite, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    tag.name = body.name.strip()
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


## @brief Elimina una etiqueta y sus asociaciones con asignaturas.
# @details Usa BEGIN IMMEDIATE y confirma el borrado en SQLite; conserva las asignaturas y su historial.
# @param tag_id Identificador entero de la etiqueta.
# @param session Sesión que bloquea y confirma el borrado.
# @return Diccionario con deleted igual al ID eliminado.
# @exception HTTPException HTTP 404 si la etiqueta no existe.
# @note DELETE /tags/{tag_id}; rol admin.
@router.delete("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    session.delete(tag)
    session.commit()
    return {"deleted": tag_id}


## @brief Calcula la cobertura de preguntas repasables en los fragmentos vigentes de una asignatura.
# @details BEGIN mantiene una misma instantánea para las consultas. Cuenta fragmentos no retirados
# de documentos sin baja lógica, cubiertos por alguna MCQ activa con payload y estado de repaso válidos.
# Las preguntas sin chunk no cubren fragmentos.
# @param slug Identificador de la asignatura.
# @param session Sesión de lectura con transacción explícita.
# @param settings Configuración para validar las MCQ del recuento.
# @return Diccionario con course_slug, total_chunks, covered_chunks, uncovered_chunks y ratio
# entre 0 y 1, igual a 0.0 si no hay fragmentos; chunks detalla id, document_id, ordinal,
# heading_path y active_questions, ordenados por documento, ordinal e ID.
# @exception HTTPException HTTP 404 si la asignatura no existe.
# @exception UnsafePathError Si el slug es inválido.
# @note GET /courses/{slug}/coverage; roles review y admin.
@router.get("/courses/{slug}/coverage", dependencies=[Depends(require_role("review"))])
def course_coverage(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN"))
    course = _get_course(session, slug)
    return {"course_slug": slug, **coverage(session, course.id, settings)}


## @brief Encola hasta n trabajos de preguntas para los fragmentos de un documento vigente.
# @details Usa BEGIN IMMEDIATE y prioriza menor cobertura de MCQ repasables, con ordinal e ID
# como desempate. Omite fragmentos retirados o con generate_chunk pending o claimed sin invalidar.
# Confirma los trabajos juntos, con prioridad manual y su contexto de generación.
# @param slug Identificador de la asignatura propietaria del documento.
# @param document_id ID entero del documento vigente.
# @param n Máximo de trabajos, de 1 a 100; 1 por defecto. Puede encolar menos si faltan candidatos.
# @param session Sesión que bloquea la selección y confirma los trabajos.
# @param settings Configuración de validez MCQ, prioridad manual y contexto de generación.
# @return Diccionario con enqueued, número de trabajos creados, y job_ids, lista de sus IDs enteros.
# @exception HTTPException HTTP 404 si falta la asignatura o el documento no existe,
# pertenece a otra asignatura o tiene baja lógica.
# @exception UnsafePathError Si el slug es inválido.
# @note POST /courses/{slug}/documents/{document_id}/generate-more; rol admin.
# n cuenta trabajos encolados, no preguntas finales.
@router.post("/courses/{slug}/documents/{document_id}/generate-more", dependencies=[Depends(require_role("admin"))])
def enqueue_more(slug: str, document_id: int, n: int = Query(1, ge=1, le=100),
                 session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    _, document = _document(session, slug, document_id)
    ids = generate_more(session, document, settings, n)
    session.commit()
    return {"enqueued": len(ids), "job_ids": ids}


## @brief Reintenta la vectorización y deduplicación de MCQ activas pendientes.
# @details Bajo BEGIN IMMEDIATE selecciona candidatas por created_at e ID con embedded_at vacío.
# Omite payloads inválidos y repara el marcador de vectores existentes; envía los demás en lote.
# Si el embedder devuelve None, los cuenta como pending. Con vectores, inserta los aceptados,
# suspende duplicados con decisión auditable o encola judge_dedup para arbitraje.
# @param limit Máximo de candidatas consultadas, de 1 a 500; 100 por defecto.
# @param session Sesión que mantiene el bloqueo y confirma los cambios del reintento.
# @param settings Configuración de validez MCQ, bandas de deduplicación y prioridad del juez.
# @param embedder Cliente que recibe enunciados y devuelve vectores o None si no están disponibles.
# @return Contadores embedded, vectores nuevos; suspended, suspensiones por duplicado;
# judged, trabajos de arbitraje; y pending, preguntas sin vector por indisponibilidad.
# Excluyen payloads inválidos y marcadores reparados de vectores existentes.
# @note POST /admin/embeddings/retry; rol admin. Las suspensiones conservan el progreso;
# sus proyecciones se publican tras el commit y quedan marcadas para reparación si fallan.
@router.post("/admin/embeddings/retry", dependencies=[Depends(require_role("admin"))])
def retry_embeddings(limit: int = Query(100, ge=1, le=500), session: Session = Depends(get_session),
                     settings: Settings = Depends(get_settings), embedder: EmbeddingClient = Depends(get_embedder)):
    from ..services.pending_embeddings import retry_questions
    session.execute(text("BEGIN IMMEDIATE"))
    outcome = retry_questions(session, settings, embedder, limit)
    from ..services.sources import retry_source_embeddings
    outcome["source_units_embedded"] = retry_source_embeddings(session, embedder, limit)
    session.commit()
    return outcome

