## @file courses.py
# @brief Consulta asignaturas, ingiere documentos y encola generación manual de preguntas.
# @details Guarda el catálogo en SQLite y las fuentes y proyecciones en DATA_DIR.
# @note El middleware responde 401 por token ausente o desconocido; require_role responde 403
# por rol insuficiente y permite siempre admin. FastAPI responde 422 por cuerpos inválidos.
# Los manejadores globales traducen UnsafePathError a HTTP 422 y OSError no capturados a HTTP 503.
"""Asignaturas, documentos, generación manual, sync inversa, rescan."""

import yaml
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_scheduler, get_session, get_settings
from ..models import (
    MATERIAL_SUBDIRS,
    MATERIAL_TYPES,
    Course,
    Document,
    Question,
    Job,
    Tag,
)
from ..security import require_role
from ..scheduler.base import Scheduler
from ..services.embeddings import EmbeddingClient
from ..services.ingest import enqueue_generation, ingest_document, rescan
from ..services.projection import (
    ProjectionValidationError, read_document_questions, sync_document_questions,
)
from ..services.questions import repair_question_states
from ..services.paths import course_path, validate_relative, validate_slug
from ..services.projection import _atomic_write

## @brief Agrupa las rutas bajo la etiqueta OpenAPI courses, sin prefijo común.
router = APIRouter(tags=["courses"])

## @brief Enumera las carpetas de materiales y salidas que crea el alta de una asignatura.
# @details Combina input/<valor de MATERIAL_SUBDIRS> con output/questions,
# output/summaries y output/scratchpad; todas las rutas son relativas a la asignatura.
COURSE_SUBDIRS = [
    *(f"input/{s}" for s in MATERIAL_SUBDIRS.values()),
    "output/questions",
    "output/summaries",
    "output/scratchpad",
]


## @brief Valida los metadatos y las etiquetas del alta de una asignatura.
class CourseCreate(BaseModel):
    ## @brief Identificador de la asignatura y de su carpeta, validado por valid_slug.
    slug: str
    ## @brief Nombre de 1 a 200 caracteres con alguno no blanco; conserva los espacios.
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    ## @brief Descripción de hasta 10000 caracteres, sin recortar y vacía por defecto.
    description: str = Field(default="", max_length=10000)
    ## @brief Hasta 100 etiquetas de entrada; lista vacía por defecto.
    tags: list[str] = Field(default_factory=list, max_length=100)

    ## @brief Comprueba el formato del slug de la asignatura.
    # @details Admite de 1 a 80 letras, números o guiones bajos Unicode y guiones;
    # rechaza el guion inicial y conserva el valor sin normalizar.
    # @param cls Clase que valida el campo.
    # @param value Slug recibido tras la validación de tipo de Pydantic.
    # @return La misma cadena si cumple las reglas de validate_slug.
    # @exception UnsafePathError Si el slug incumple el formato.
    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value):
        return validate_slug(value)

    ## @brief Comprueba los nombres de etiquetas, recorta sus espacios y elimina duplicados.
    # @details Rechaza nombres vacíos tras strip o de más de 120 caracteres antes del recorte.
    # @param cls Clase que valida el campo.
    # @param values Cadenas del campo tags ya validadas por Pydantic.
    # @return Nueva lista de nombres recortados y únicos, en orden de primera aparición;
    # distingue mayúsculas.
    # @exception ValueError Si alguna etiqueta está vacía o supera los 120 caracteres.
    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        if any(not name.strip() or len(name) > 120 for name in values):
            raise ValueError("etiqueta vacía o demasiado larga")
        return list(dict.fromkeys(name.strip() for name in values))


## @brief Valida la selección de documentos para una generación manual por lote.
# @note Los IDs repetidos se admiten; enqueue_generation los deduplica y omite los desconocidos.
class GenerateRequest(BaseModel):
    ## @brief Lista obligatoria de 1 a 500 IDs de documentos, comprobados por valid_ids.
    document_ids: list[int] = Field(min_length=1, max_length=500)

    ## @brief Comprueba que document_ids sea una lista de enteros positivos sin convertir sus elementos.
    # @details Exige tipo int exacto y valor mayor que cero; rechaza booleanos, cadenas y decimales.
    # @param cls Clase que valida el campo.
    # @param value Valor bruto de document_ids, antes de la conversión de Pydantic.
    # @return La misma lista; el campo comprueba después sus límites de longitud.
    # @exception ValueError Si el valor no es una lista o contiene un elemento no admitido.
    @field_validator("document_ids", mode="before")
    @classmethod
    def valid_ids(cls, value):
        if not isinstance(value, list) or any(type(i) is not int or i < 1 for i in value):
            raise ValueError("document_ids debe contener enteros positivos")
        return value


## @brief Recupera una asignatura por su slug tras comprobar el formato.
# @param session Sesión del catálogo.
# @param slug Identificador sujeto a las reglas de validate_slug.
# @return Instancia ORM Course con el slug solicitado.
# @exception UnsafePathError Si el slug es inválido.
# @exception HTTPException HTTP 404 si la asignatura no existe.
def _get_course(session: Session, slug: str) -> Course:
    validate_slug(slug)
    course = session.execute(
        select(Course).where(Course.slug == slug)
    ).scalar_one_or_none()
    if course is None:
        raise HTTPException(404, f"asignatura desconocida: {slug}")
    return course


## @brief Convierte una asignatura en sus metadatos públicos y nombres de etiquetas.
# @param course Asignatura ORM con su relación tags accesible.
# @return Diccionario con id, slug, name, description, review_group_id y tags como lista de cadenas.
def _serialize_course(course: Course) -> dict:
    return {
        "id": course.id,
        "slug": course.slug,
        "name": course.name,
        "description": course.description,
        "review_group_id": course.review_group_id,
        "tags": [t.name for t in course.tags],
    }


## @brief Convierte un documento en sus metadatos y cuenta los fragmentos vigentes.
# @param doc Documento ORM con su relación chunks accesible.
# @return Diccionario con id, relative_path, material_type, language, content_hash y chunks,
# que cuenta fragmentos con retired_at igual a None; deleted_at es una cadena ISO o None.
def _serialize_document(doc: Document) -> dict:
    return {
        "id": doc.id,
        "relative_path": doc.relative_path,
        "material_type": doc.material_type,
        "language": doc.language,
        "content_hash": doc.content_hash,
        "chunks": sum(chunk.retired_at is None for chunk in doc.chunks),
        "deleted_at": doc.deleted_at.isoformat() if doc.deleted_at else None,
    }


## @brief Recupera todas las asignaturas ordenadas por slug.
# @param session Sesión del catálogo.
# @return Diccionario con courses, lista de metadatos de _serialize_course, vacía si no hay asignaturas.
# @note GET /courses; roles review y admin; sin paginación.
@router.get("/courses", dependencies=[Depends(require_role("review"))])
def list_courses(session: Session = Depends(get_session)):
    courses = session.scalars(select(Course).order_by(Course.slug)).all()
    return {"courses": [_serialize_course(c) for c in courses]}


## @brief Crea una asignatura con sus etiquetas, carpetas y course.yaml.
# @details Usa BEGIN IMMEDIATE para comprobar el slug y registrar el alta.
# Reutiliza etiquetas por nombre y crea las ausentes. Escribe name y description en
# course.yaml mediante reemplazo atómico antes de confirmar SQLite.
# @param body Slug, nombre, descripción y etiquetas ya validados por CourseCreate.
# @param session Sesión que bloquea y confirma el alta con sus asociaciones.
# @param settings Configuración de data_dir para crear la carpeta de la asignatura.
# @return Metadatos de la asignatura creada, serializados por _serialize_course.
# @exception HTTPException HTTP 409 si el slug ya existe.
# @exception UnsafePathError Si alguna ruta sale del almacén o contiene enlaces simbólicos.
# @exception OSError Si falla la creación de carpetas o la escritura del YAML.
# @note POST /courses; rol admin; HTTP 201. Las carpetas y el YAML escritos permanecen
# si falla el commit de SQLite.
@router.post("/courses", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_course(
    body: CourseCreate,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    session.execute(text("BEGIN IMMEDIATE"))
    course_dir = course_path(settings, body.slug)
    # Comprobamos todas las rutas antes de crear carpetas.
    for subdir in COURSE_SUBDIRS:
        course_path(settings, body.slug, subdir)
    if session.execute(
        select(Course).where(Course.slug == body.slug)
    ).scalar_one_or_none():
        raise HTTPException(409, f"slug ya existe: {body.slug}")
    course = Course(slug=body.slug, name=body.name, description=body.description)
    for tag_name in body.tags:
        tag = session.execute(
            select(Tag).where(Tag.name == tag_name)
        ).scalar_one_or_none() or Tag(name=tag_name)
        course.tags.append(tag)
    session.add(course)
    for subdir in COURSE_SUBDIRS:
        course_path(settings, body.slug, subdir).mkdir(parents=True, exist_ok=True)
    _atomic_write(course_path(settings, body.slug, "course.yaml"),
        yaml.safe_dump({"name": body.name, "description": body.description},
                       allow_unicode=True)
    )
    session.commit()
    return _serialize_course(course)


## @brief Recupera los metadatos de una asignatura y sus documentos indexados.
# @details Incluye documentos con baja lógica y cuenta solo sus fragmentos no retirados.
# @param slug Identificador de la asignatura.
# @param session Sesión con acceso al catálogo y sus relaciones.
# @return Metadatos de _serialize_course con documents, lista de documentos de _serialize_document.
# @exception HTTPException HTTP 404 si la asignatura no existe.
# @exception UnsafePathError Si el slug es inválido.
# @note GET /courses/{slug}; roles review y admin. No impone un orden a documents.
@router.get("/courses/{slug}", dependencies=[Depends(require_role("review"))])
def get_course(slug: str, session: Session = Depends(get_session)):
    course = _get_course(session, slug)
    documents = session.scalars(
        select(Document).where(Document.course_id == course.id)
    ).all()
    return {
        **_serialize_course(course),
        "documents": [_serialize_document(d) for d in documents],
    }


## @brief Publica un Markdown UTF-8 e ingiere su contenido en una asignatura.
# @details Admite un nombre relativo seguro con subcarpetas y extensión exacta .md.
# Usa BEGIN IMMEDIATE y publica la fuente en input/<subdirectorio de material>/<nombre>
# antes de que ingest_document confirme el índice. Reutiliza los fragmentos si el contenido
# y la versión de fragmentación no cambian; puede restaurar documentos, retirar fragmentos
# y suspender preguntas sin origen vigente. Los vectores no disponibles quedan pendientes.
# @param slug Identificador de la asignatura propietaria de la fuente.
# @param file Archivo cuyo filename se valida; se lee desde la posición actual del flujo.
# @param material_type Tipo de material: note por defecto, exercise o exam.
# @param session Sesión de escritura que confirma ingest_document.
# @param settings Configuración de data_dir, max_upload_bytes, fragmentación y vectores.
# @param embedder Cliente para vectorizar los fragmentos pendientes.
# @return Metadatos de _serialize_document con outcome igual a new, changed o unchanged.
# @exception HTTPException HTTP 404 si falta la asignatura; 413 si supera max_upload_bytes;
# 422 si material_type no se admite, falta la extensión .md o el contenido no es UTF-8.
# @exception UnsafePathError Si el slug, filename o destino no son seguros.
# @exception OSError Si falla la lectura o publicación de la fuente.
# @note POST /courses/{slug}/documents; roles sync y admin; HTTP 201. La fuente permanece
# si falla la ingesta y rescan permite recuperarla. Las proyecciones se intentan publicar
# tras el commit; esta subida no encola generación de preguntas.
@router.post(
    "/courses/{slug}/documents",
    status_code=201,
    dependencies=[Depends(require_role("sync"))],
)
def upload_document(
    slug: str,
    file: UploadFile,
    material_type: str = "note",
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    """Subida por API: ingiere inmediatamente (decisión 8)."""
    if material_type not in MATERIAL_TYPES:
        raise HTTPException(422, f"material_type inválido: {material_type}")
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    filename = validate_relative(file.filename or "")
    if not filename.endswith(".md"):
        raise HTTPException(422, "solo se admiten archivos .md")
    # Leemos un byte adicional para detectar si se supera max_upload_bytes.
    raw = file.file.read(settings.max_upload_bytes + 1)
    if len(raw) > settings.max_upload_bytes:
        raise HTTPException(413, "Markdown demasiado grande")
    try:
        markdown = raw.decode("utf-8")
    except UnicodeError as exc:
        raise HTTPException(422, "Markdown debe ser UTF-8") from exc
    relative_path = f"input/{MATERIAL_SUBDIRS[material_type]}/{filename}"
    target = course_path(settings, slug, relative_path)
    _atomic_write(target, markdown)
    document, outcome = ingest_document(
        session, course, relative_path, markdown, material_type, settings, embedder
    )
    return {**_serialize_document(document), "outcome": outcome}


## @brief Encola la generación manual de preguntas para los documentos seleccionados.
# @details enqueue_generation bloquea la escritura y confirma el lote. Deduplica IDs,
# omite documentos ausentes o con baja lógica y fragmentos retirados; evita otro generate_chunk
# pending o claimed por fragmento. Los trabajos guardan su contexto y reciben prioridad manual.
# @param body Selección de 1 a 500 IDs enteros positivos validada por GenerateRequest.
# @param session Sesión cuya transacción abre y confirma enqueue_generation.
# @param settings Configuración de prioridad manual y contexto de generación.
# @return Diccionario con enqueued, número de trabajos creados, que puede ser cero.
# @note POST /generation; rol admin. Encola los trabajos para ejecutarlos después.
@router.post("/generation", dependencies=[Depends(require_role("admin"))])
def generate(
    body: GenerateRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Confirmación manual por lote (decisión 9)."""
    enqueued = enqueue_generation(session, body.document_ids, settings)
    return {"enqueued": enqueued}


## @brief Importa las preguntas editadas en las proyecciones de una asignatura.
# @details Lee solo el frontmatter YAML de documentos sin baja lógica, ordenados por ID;
# omite archivos ausentes. Actualiza payloads, importa UUID nuevos como MCQ activas sin chunk
# y suspende preguntas activas ausentes del archivo; conserva el historial y no adopta el estado
# del YAML. Confirma el lote y los estados de repaso en un único commit bajo BEGIN IMMEDIATE.
# @param slug Identificador de la asignatura cuyas proyecciones se importan.
# @param session Sesión que bloquea, aplica y confirma el lote.
# @param settings Configuración de rutas de proyección y validación MCQ.
# @param scheduler Planificador para reconstruir los estados de repaso ausentes.
# @return Contadores updated, imported y suspended acumulados entre los documentos procesados.
# @exception HTTPException HTTP 404 si falta la asignatura; 422, con rollback del lote,
# si hay una proyección pendiente o inválida, una MCQ inválida o UUID repetidos o de otro documento.
# @exception UnsafePathError Si el slug es inválido.
# @note POST /courses/{slug}/sync; rol admin. No reescribe las proyecciones;
# una lista questions vacía suspende todas las preguntas activas del documento.
@router.post(
    "/courses/{slug}/sync", dependencies=[Depends(require_role("admin"))]
)
def sync_questions(
    slug: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    scheduler: Scheduler = Depends(get_scheduler),
):
    """Sync inversa manual de la proyección a disco (decisión 16)."""
    course = _get_course(session, slug)
    totals = {"updated": 0, "imported": 0, "suspended": 0}
    try:
        session.execute(text("BEGIN IMMEDIATE"))
        # Preparamos plans con los documentos y bloques antes de aplicar los cambios.
        plans, seen = [], set()
        for document in session.scalars(select(Document).where(
            Document.course_id == course.id, Document.deleted_at.is_(None),
        ).order_by(Document.id)):
            blocks = read_document_questions(document, settings)
            if blocks is None:
                continue
            # Comprobamos con seen que cada UUID aparezca en un solo documento.
            for block in blocks:
                if block["id"] in seen:
                    raise ProjectionValidationError(f"UUID duplicado entre documentos: {block['id']}")
                seen.add(block["id"])
            plans.append((document, blocks))
        for document, blocks in plans:
            stats = sync_document_questions(session, document, settings, blocks)
            # Acumulamos los contadores de cada documento.
            for key in totals:
                totals[key] += stats[key]
        # Reconstruimos los estados de repaso que falten para los UUID del lote.
        repair_question_states(session, scheduler, list(seen))
        session.commit()
    except ProjectionValidationError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from exc
    return totals


## @brief Reconcilia las fuentes de DATA_DIR con el catálogo y el índice documental.
# @details rescan crea asignaturas ausentes, actualiza metadatos desde course.yaml e ingiere
# los Markdown admitidos. Si desaparece una fuente, marca su baja lógica, suspende preguntas,
# retira vectores e invalida trabajos de fragmentos; conserva el historial y programa proyecciones.
# @param session Sesión usada por las sucesivas transacciones de rescan.
# @param settings Configuración de data_dir, materiales, fragmentación y embeddings.
# @param embedder Cliente para vectorizar los fragmentos pendientes.
# @return Diccionario con courses, número de asignaturas creadas, y documents_new,
# documents_changed y documents_gone, contadores de altas, cambios y nuevas bajas lógicas.
# @exception HTTPException HTTP 422 al capturar ValueError o yaml.YAMLError, incluidos
# metadatos inválidos, rutas inseguras o texto que no puede decodificarse.
# @exception OSError Si falla el acceso al disco.
# @note POST /admin/rescan; rol admin. Cada ingesta confirma su transacción y hay un commit
# final; el rollback por error solo revierte lo pendiente. El escaneo no encola generación.
@router.post("/admin/rescan", dependencies=[Depends(require_role("admin"))])
def admin_rescan(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    embedder: EmbeddingClient = Depends(get_embedder),
):
    """Única vía de detectar archivos copiados por el explorador (decisión 8)."""
    try:
        return rescan(session, settings, embedder)
    except (ValueError, yaml.YAMLError) as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from exc
