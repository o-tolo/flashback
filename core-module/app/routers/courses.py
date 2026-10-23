## @file courses.py
# @brief Expone el catálogo de asignaturas, la ingesta de documentos y las operaciones manuales de generación
# y sincronización.
# @details Las rutas delegan la persistencia y la proyección en servicios compartidos.
# SQLite conserva el catálogo y las preguntas; DATA_DIR contiene las fuentes y sus proyecciones.
# Cada operación documenta dónde se confirma la transacción y qué efectos de disco quedan fuera de ella.
# @note require_role permite siempre admin: las consultas admiten review/admin y la subida sync/admin.
# El middleware rechaza tokens ausentes o desconocidos con 401; las dependencias rechazan roles con 403.
# La aplicación traduce UnsafePathError a HTTP 422 y OSError no capturados a HTTP 503.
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

## @brief Agrupa las rutas del catálogo y sus operaciones documentales bajo la etiqueta OpenAPI courses.
# @details No añade un prefijo común; cada decorador declara su ruta y su dependencia de autorización.
router = APIRouter(tags=["courses"])

## @brief Define las carpetas de entrada y salida creadas al dar de alta una asignatura.
# @details Expande MATERIAL_SUBDIRS en input/apuntes, input/ejercicios e input/pruebas,
# y añade output/questions, output/summaries y output/scratchpad. Son rutas relativas al curso;
# create_course valida todas antes de crearlas, y su creación no participa en el rollback de SQLite.
COURSE_SUBDIRS = [
    *(f"input/{s}" for s in MATERIAL_SUBDIRS.values()),
    "output/questions",
    "output/summaries",
    "output/scratchpad",
]


## @brief Valida los metadatos y las etiquetas necesarios para crear una asignatura.
# @details El slug se comprueba como componente de ruta; name debe contener algún carácter no blanco.
# Las etiquetas se validan, se recortan y se deduplican conservando el orden. El DTO no crea carpetas
# ni escribe en la base de datos; los errores de validación del cuerpo producen HTTP 422 en FastAPI.
class CourseCreate(BaseModel):
    ## @brief Identificador de carpeta de 1 a 80 caracteres Unicode de palabra o guiones, sin guion inicial.
    slug: str
    ## @brief Nombre obligatorio de 1 a 200 caracteres con algún carácter no blanco; el alta conserva sus
    # espacios.
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    ## @brief Descripción de hasta 10000 caracteres, vacía por defecto y conservada sin recortar.
    description: str = Field(default="", max_length=10000)
    ## @brief Hasta 100 etiquetas de entrada; cada nombre no vacío admite 120 caracteres antes de recortarse.
    tags: list[str] = Field(default_factory=list, max_length=100)

    ## @brief Comprueba que el slug puede identificar de forma segura una asignatura y su carpeta.
    # @details Delega en validate_slug sin normalizar el valor: admite letras, números y guion bajo
    # Unicode, además de guiones; exige entre 1 y 80 caracteres y prohíbe un guion al principio.
    # No consulta el catálogo ni comprueba si ya existe el identificador.
    # @param cls Clase del DTO o modelo que ejecuta esta validación.
    # @param value Cadena del campo slug recibida tras la validación de tipo de Pydantic.
    # @return La misma cadena si satisface las reglas del componente de ruta.
    # @exception UnsafePathError Si el slug incumple el formato; Pydantic lo incorpora al error del DTO.
    @field_validator("slug")
    @classmethod
    def valid_slug(cls, value):
        return validate_slug(value)

    ## @brief Valida, recorta y deduplica los nombres de las etiquetas de una asignatura.
    # @details Rechaza cualquier nombre vacío tras strip o con más de 120 caracteres antes de strip.
    # Después elimina espacios exteriores y duplicados exactos, preservando la primera aparición.
    # La comparación distingue mayúsculas y no modifica la lista original ni persiste asociaciones.
    # @param cls Clase del DTO o modelo que ejecuta esta validación.
    # @param values Lista de cadenas del campo tags ya validada por Pydantic.
    # @return Nueva lista de nombres recortados y únicos en el orden de entrada.
    # @exception ValueError Si alguna etiqueta está vacía o supera el límite de longitud.
    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        if any(not name.strip() or len(name) > 120 for name in values):
            raise ValueError("etiqueta vacía o demasiado larga")
        return list(dict.fromkeys(name.strip() for name in values))


## @brief Representa la selección explícita de documentos para una generación manual por lote.
# @details Exige una lista de 1 a 500 identificadores enteros positivos; los duplicados son válidos
# en el cuerpo y el servicio los elimina al encolar. No verifica aquí la existencia de los documentos.
# Un cuerpo inválido produce HTTP 422 antes de ejecutar la ruta.
class GenerateRequest(BaseModel):
    ## @brief Lista obligatoria de 1 a 500 IDs positivos; no admite booleanos ni conversiones desde cadenas o
    # decimales.
    document_ids: list[int] = Field(min_length=1, max_length=500)

    ## @brief Rechaza identificadores que no sean enteros positivos antes de cualquier coerción de Pydantic.
    # @details Comprueba que el contenedor sea una lista y que cada elemento tenga tipo int exacto
    # y valor mayor que cero; bool se rechaza aunque herede de int. La longitud la valida el campo.
    # No deduplica, no copia y no consulta la base de datos.
    # @param cls Clase del DTO o modelo que ejecuta esta validación.
    # @param value Valor bruto del campo document_ids, todavía sin convertir.
    # @return La misma lista de enteros positivos; el campo comprueba después sus límites de longitud.
    # @exception ValueError Si el valor no es una lista o contiene elementos de tipo o valor no admitidos.
    @field_validator("document_ids", mode="before")
    @classmethod
    def valid_ids(cls, value):
        if not isinstance(value, list) or any(type(i) is not int or i < 1 for i in value):
            raise ValueError("document_ids debe contener enteros positivos")
        return value


## @brief Recupera una asignatura por su slug tras validar el formato del identificador.
# @details Consulta la unicidad de Course.slug sin comprobar la existencia de su carpeta en disco.
# No abre un bloqueo explícito ni confirma o revierte la transacción del llamador.
# @param session Sesión SQLAlchemy usada para consultar el catálogo.
# @param slug Identificador de asignatura sujeto a las reglas de validate_slug.
# @return Instancia ORM Course asociada al slug solicitado.
# @exception UnsafePathError Si el slug es inválido; el manejador global lo presenta como HTTP 422.
# @exception HTTPException Código 404 si no existe la asignatura en el catálogo.
def _get_course(session: Session, slug: str) -> Course:
    validate_slug(slug)
    course = session.execute(
        select(Course).where(Course.slug == slug)
    ).scalar_one_or_none()
    if course is None:
        raise HTTPException(404, f"asignatura desconocida: {slug}")
    return course


## @brief Convierte una asignatura ORM en los metadatos públicos del catálogo.
# @details Incluye nombres de etiquetas sin exponer objetos de relación ni imponer un orden adicional.
# Acceder a course.tags puede cargar la relación mediante la sesión; no modifica ni confirma datos.
# @param course Instancia Course con sus metadatos y su relación de etiquetas accesibles.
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


## @brief Serializa un documento contando exclusivamente sus fragmentos vigentes.
# @details chunks cuenta los elementos con retired_at igual a None, sin devolver su contenido.
# Conserva la baja lógica mediante deleted_at en formato ISO o None. La lectura de doc.chunks
# puede cargar la relación ORM; no altera registros, vectores ni archivos.
# @param doc Documento ORM cuya relación de fragmentos puede leerse.
# @return Diccionario con id, relative_path, material_type, language, content_hash,
# chunks como entero y deleted_at como cadena ISO o None.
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


## @brief Lista las asignaturas registradas ordenadas por slug.
# @details Consulta todo el catálogo sin paginación ni comprobación de las carpetas del curso.
# Serializa metadatos y etiquetas sin modificar datos ni confirmar la sesión.
# @param session Sesión de lectura proporcionada por get_session para la petición.
# @return Diccionario con courses, lista de metadatos con id, slug, name, description,
# review_group_id y tags; devuelve una lista vacía si no hay asignaturas.
# @exception HTTPException Código 403 si la dependencia recibe un rol distinto de review o admin.
# @note GET /courses; roles review y admin.
@router.get("/courses", dependencies=[Depends(require_role("review"))])
def list_courses(session: Session = Depends(get_session)):
    courses = session.scalars(select(Course).order_by(Course.slug)).all()
    return {"courses": [_serialize_course(c) for c in courses]}


## @brief Crea una asignatura con sus etiquetas, estructura de carpetas y course.yaml.
# @details BEGIN IMMEDIATE serializa la comprobación del slug y el alta del catálogo.
# Valida todas las rutas de COURSE_SUBDIRS antes de crearlas; reutiliza etiquetas por nombre
# y crea las ausentes. Publica name y description en course.yaml mediante reemplazo atómico
# antes de session.commit. El nombre se guarda tal como llega, sin strip.
# La transacción de SQLite es única, pero las carpetas y el YAML ya escritos no se revierten
# si falla el commit; el cierre de la sesión revierte los cambios de base de datos pendientes.
# @param body CourseCreate con slug seguro, nombre, descripción y etiquetas ya normalizadas.
# @param session Sesión que adquiere el bloqueo de escritura y confirma el alta y sus asociaciones.
# @param settings Configuración cuyo data_dir determina la ubicación física de la asignatura.
# @return Metadatos de la asignatura creada: id, slug, name, description, review_group_id y tags.
# @exception HTTPException Código 403 si el rol no es admin; código 409 si el slug ya existe.
# @exception UnsafePathError Si una ruta sale del almacén o contiene enlaces simbólicos; se expone como HTTP
# 422.
# @exception OSError Si falla la creación o escritura de archivos; el manejador global responde HTTP 503.
# @note POST /courses; rol admin; respuesta satisfactoria HTTP 201. El cuerpo inválido produce HTTP 422.
@router.post("/courses", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_course(
    body: CourseCreate,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    session.execute(text("BEGIN IMMEDIATE"))
    course_dir = course_path(settings, body.slug)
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


## @brief Consulta los metadatos de una asignatura junto con todos sus documentos indexados.
# @details Incluye documentos con baja lógica y sus fechas, contando solo fragmentos no retirados.
# No ordena explícitamente los documentos, no consulta las fuentes en disco y no escribe datos.
# Las consultas no abren el snapshot explícito que emplea la ruta de cobertura.
# @param slug Identificador de la asignatura a consultar.
# @param session Sesión con acceso al catálogo, las etiquetas y los fragmentos relacionados.
# @return Diccionario con id, slug, name, description, review_group_id, tags y documents;
# cada documento contiene id, relative_path, material_type, language, content_hash, chunks y deleted_at.
# @exception HTTPException Código 403 para roles distintos de review/admin; código 404 si no existe la
# asignatura.
# @exception UnsafePathError Si el slug es inválido; se expone como HTTP 422.
# @note GET /courses/{slug}; roles review y admin.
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


## @brief Publica un Markdown UTF-8 e ingiere inmediatamente su contenido en la asignatura.
# @details Admite material_type note, exercise o exam y un nombre relativo seguro terminado
# exactamente en .md; puede contener subcarpetas. Lee como máximo max_upload_bytes más un byte
# para detectar el exceso. BEGIN IMMEDIATE protege el catálogo durante la operación.
# Escribe primero la fuente con reemplazo atómico en input/<subdirectorio de material>/<nombre>;
# ingest_document confirma después el documento, los fragmentos y los cambios de procedencia.
# La ingesta es idempotente por contenido y versión de fragmentación; puede restaurar documentos,
# retirar fragmentos y suspender preguntas cuyo origen desapareció. Los embeddings no disponibles
# quedan pendientes. Las proyecciones solicitadas se intentan publicar tras el commit.
# El archivo fuente y SQLite no forman una transacción conjunta: si falla la ingesta, la fuente
# publicada permanece y rescan puede recuperarla. La subida no encola generación de preguntas.
# @param slug Identificador de una asignatura existente a la que pertenece la fuente.
# @param file UploadFile cuyo filename se valida y cuyo flujo binario se lee desde su posición actual.
# @param material_type Tipo de material; note por defecto, exercise o exam para los otros subdirectorios.
# @param session Sesión con bloqueo de escritura; ingest_document realiza el commit.
# @param settings Configuración de data_dir, límite de subida y reglas de fragmentación y vectores.
# @param embedder Cliente que intenta vectorizar los fragmentos pendientes durante la ingesta.
# @return Diccionario con id, relative_path, material_type, language, content_hash, chunks,
# deleted_at y outcome; outcome vale new, changed o unchanged según el resultado de la ingesta.
# @exception HTTPException Código 403 si el rol no es sync/admin; 404 si no existe la asignatura;
# 413 si excede max_upload_bytes; 422 si el material no está admitido, falta la extensión .md o no es UTF-8.
# @exception UnsafePathError Si el slug, filename o destino no son seguros; se expone como HTTP 422.
# @exception OSError Si falla la lectura o publicación de la fuente; se expone globalmente como HTTP 503.
# @note POST /courses/{slug}/documents; roles sync y admin; respuesta satisfactoria HTTP 201.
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


## @brief Confirma la generación manual de preguntas para un lote explícito de documentos.
# @details enqueue_generation adquiere el bloqueo de escritura y confirma todo el lote en SQLite.
# Deduplica IDs conservando el orden, omite documentos inexistentes o con baja lógica y fragmentos
# retirados, y evita otro generate_chunk pending o claimed para el mismo fragmento.
# Cada trabajo nuevo recibe prioridad manual y un snapshot de su contexto. La ruta solo encola;
# no ejecuta el modelo ni escribe preguntas o proyecciones durante esta petición.
# @param body GenerateRequest con entre 1 y 500 IDs enteros positivos de documentos.
# @param session Sesión cuya transacción abre y confirma el servicio de encolado.
# @param settings Configuración de prioridad manual y del contexto de generación.
# @return Diccionario con enqueued, número de trabajos realmente creados; puede ser cero.
# @exception HTTPException Código 403 si el rol no es admin.
# @note POST /generation; rol admin. Un cuerpo inválido produce HTTP 422; un ID desconocido se omite.
@router.post("/generation", dependencies=[Depends(require_role("admin"))])
def generate(
    body: GenerateRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Confirmación manual por lote (decisión 9)."""
    enqueued = enqueue_generation(session, body.document_ids, settings)
    return {"enqueued": enqueued}


## @brief Importa manualmente las preguntas editadas en las proyecciones de una asignatura.
# @details Bajo BEGIN IMMEDIATE recorre documentos presentes por ID y prepara plans con sus bloques
# de frontmatter YAML; omite archivos ausentes y no importa ediciones del cuerpo legible.
# seen detecta UUID canónicos repetidos entre documentos antes de aplicar los planes.
# Rechaza proyecciones pendientes, frontmatter ilegible o incoherente y preguntas que no sean MCQ válidas.
# Al aplicar, actualiza payloads existentes, importa UUID nuevos como preguntas manuales activas sin chunk
# y suspende preguntas activas ausentes del archivo; no borra historial ni adopta el estado del YAML.
# También detecta UUID asociados a otros documentos y repara estados de repaso ausentes para seen.
# Un único commit confirma los planes y los estados. ProjectionValidationError provoca rollback
# completo del lote y HTTP 422; otros errores quedan sujetos al cierre de sesión. No reescribe las
# proyecciones.
# @param slug Identificador de la asignatura cuyas proyecciones se importan.
# @param session Sesión que consulta, bloquea, aplica y confirma el lote completo de SQLite.
# @param settings Configuración de rutas de proyección y validación del contenido MCQ.
# @param scheduler Planificador usado para reconstruir los estados de repaso que falten.
# @return Diccionario de contadores updated, imported y suspended acumulados entre los documentos procesados.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la asignatura;
# 422 si una proyección, sus preguntas o sus UUID incumplen las reglas de sincronización.
# @exception UnsafePathError Si el slug es inválido; el manejador global responde HTTP 422.
# @note POST /courses/{slug}/sync; rol admin. Un archivo ausente se omite; una lista questions vacía
# suspende las preguntas activas asociadas al documento.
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
        plans, seen = [], set()
        for document in session.scalars(select(Document).where(
            Document.course_id == course.id, Document.deleted_at.is_(None),
        ).order_by(Document.id)):
            blocks = read_document_questions(document, settings)
            if blocks is None:
                continue
            for block in blocks:
                if block["id"] in seen:
                    raise ProjectionValidationError(f"UUID duplicado entre documentos: {block['id']}")
                seen.add(block["id"])
            plans.append((document, blocks))
        for document, blocks in plans:
            stats = sync_document_questions(session, document, settings, blocks)
            for key in totals:
                totals[key] += stats[key]
        repair_question_states(session, scheduler, list(seen))
        session.commit()
    except ProjectionValidationError as exc:
        session.rollback()
        raise HTTPException(422, str(exc)) from exc
    return totals


## @brief Reconcilia manualmente las fuentes de DATA_DIR con el catálogo y el índice documental.
# @details rescan recorre las carpetas de cursos y sus Markdown de materiales admitidos, crea
# asignaturas ausentes y actualiza name/description desde course.yaml cuando existe.
# Ingiere documentos nuevos, modificados o reaparecidos. Si una fuente indexada ya no existe,
# marca su baja lógica, suspende sus preguntas activas, retira vectores e invalida trabajos de fragmentos;
# conserva los registros históricos y programa las proyecciones correspondientes tras el commit.
# Cada ingesta confirma su propia transacción y el servicio hace un commit final: el recorrido
# no es atómico en conjunto. El rollback del manejador solo revierte la transacción aún pendiente,
# de modo que un error posterior no deshace documentos ya confirmados.
# @param session Sesión usada por rescan en sus transacciones sucesivas de catálogo e ingesta.
# @param settings Configuración de data_dir, materiales, fragmentación y embeddings.
# @param embedder Cliente para intentar vectorizar los fragmentos pendientes encontrados.
# @return Diccionario con courses, número de asignaturas creadas, y documents_new,
# documents_changed y documents_gone, contadores de altas, cambios y nuevas bajas lógicas.
# @exception HTTPException Código 403 si el rol no es admin; 422 al capturar ValueError o yaml.YAMLError,
# incluidos metadatos inválidos, rutas inseguras o texto que no puede decodificarse.
# @exception OSError Si falla el acceso al disco; el manejador global responde HTTP 503.
# @note POST /admin/rescan; rol admin. El escaneo y la generación son acciones manuales independientes.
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
