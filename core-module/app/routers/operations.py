## @file operations.py
# @brief Expone la administración de asignaturas, etiquetas, trabajos manuales y estados de preguntas.
# @details Las mutaciones coordinan el catálogo SQLite con metadatos y proyecciones de DATA_DIR;
# cada ruta indica sus bloqueos, commits y los efectos de disco que no comparten la transacción.
# Los trabajos de generación se encolan para su ejecución posterior, sin invocar aquí el modelo generador.
# @note Las consultas admiten review/admin y las mutaciones requieren admin; admin accede a todas las rutas.
# El middleware responde 401 por token ausente o desconocido y require_role lanza 403 por rol insuficiente.
# FastAPI responde 422 por cuerpos o parámetros inválidos; UnsafePathError se traduce globalmente a 422
# y OSError no capturados a 503. get_session cierra la sesión y revierte transacciones pendientes.
"""Operación administrativa y generación exclusivamente manual."""

import hashlib
from uuid import uuid4
from typing import Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..deps import get_embedder, get_scheduler, get_session, get_settings
from ..models import Document, GeneratedArtifact, Job, Question, QuestionState, ReviewLog, JudgeDecision, Tag, utcnow
from ..scheduler.base import Scheduler
from ..security import require_role
from ..services.embeddings import EmbeddingClient
from ..services.generation import generate_more
from ..services.paths import course_path, data_path
from ..services.projection import _atomic_write, project_document_questions
from ..services.mcq import validate_mcq
from ..services.questions import question_document, question_source_is_current, repair_question_states
from ..services.judges import SUSPENDING_VERDICTS
from ..services.stats import coverage
from .courses import CourseCreate, _get_course, _serialize_course

## @brief Registra las rutas de operación bajo la etiqueta OpenAPI operations, sin prefijo común.
# @details Cada decorador especifica su URL y el rol requerido; comparte con courses los helpers de catálogo.
router = APIRouter(tags=["operations"])


## @brief Valida el reemplazo de los metadatos editables y las etiquetas de una asignatura.
# @details El cuerpo exige name y no permite cambiar el slug mediante sus campos declarados.
# description y tags toman sus valores vacíos si se omiten, por lo que update_course sustituye
# también esos datos. La normalización de etiquetas se comparte con CourseCreate; el DTO no persiste cambios.
class CourseUpdate(BaseModel):
    ## @brief Nombre de 1 a 200 caracteres con algún carácter no blanco; la ruta elimina sus espacios
    # exteriores.
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    ## @brief Descripción de hasta 10000 caracteres; omitirla reemplaza la descripción existente por una
    # cadena vacía.
    description: str = Field(default="", max_length=10000)
    ## @brief Lista de hasta 100 etiquetas de entrada, recortadas y deduplicadas; omitirla vacía las
    # asociaciones.
    tags: list[str] = Field(default_factory=list, max_length=100)

    ## @brief Aplica a las etiquetas de actualización las mismas reglas que al crear una asignatura.
    # @details Delega en CourseCreate.valid_tags: comprueba nombres no vacíos tras strip y una
    # longitud máxima de 120 caracteres antes del recorte; deduplica por nombre recortado exacto.
    # Conserva el orden de primera aparición y no consulta ni modifica etiquetas persistidas.
    # @param cls Clase del DTO o modelo que ejecuta esta validación.
    # @param values Lista de cadenas del campo tags ya validada por Pydantic.
    # @return Nueva lista de nombres recortados y únicos, con distinción de mayúsculas.
    # @exception ValueError Si hay una etiqueta vacía o demasiado larga; Pydantic informa del cuerpo inválido.
    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        return CourseCreate.valid_tags(values)


## @brief Valida el nombre de una etiqueta en las operaciones de creación y actualización.
# @details Exige entre 1 y 120 caracteres y al menos uno no blanco. El DTO conserva los espacios;
# las rutas aplican strip antes de persistir y la restricción de base de datos resuelve la unicidad.
class TagWrite(BaseModel):
    ## @brief Nombre obligatorio de la etiqueta; el límite de 120 caracteres se comprueba antes del recorte de
    # la ruta.
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")


## @brief Restringe el cambio administrativo de una pregunta a activación o suspensión.
# @details La reactivación requiere comprobaciones de fuente, decisiones del juez y MCQ en la ruta.
# El DTO solo acepta los literales declarados; stale no se puede solicitar mediante este cuerpo.
class QuestionStatusWrite(BaseModel):
    ## @brief Estado solicitado, active o suspended; el campo es obligatorio y no modifica por sí mismo el
    # progreso.
    status: Literal["active", "suspended"]


## @brief Obtiene una etiqueta por su clave primaria o informa de que no existe.
# @details Usa Session.get, que puede reutilizar la identidad ya cargada. No adquiere un bloqueo
# explícito ni confirma o revierte la transacción; el llamador decide el uso posterior de la entidad.
# @param session Sesión SQLAlchemy utilizada para resolver la etiqueta.
# @param tag_id Identificador entero de la etiqueta solicitada.
# @return Instancia ORM Tag correspondiente al identificador.
# @exception HTTPException Código 404 si no existe la etiqueta.
def _tag(session, tag_id):
    tag = session.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(404, "etiqueta desconocida")
    return tag


## @brief Confirma una transacción y convierte los fallos de integridad en un conflicto de nombre.
# @details session.commit incluye el flush de todos los cambios pendientes de la sesión.
# Cualquier IntegrityError, incluidas carreras de unicidad, provoca rollback de la transacción
# completa y se traduce al mismo HTTP 409; no distingue otras causas de integridad.
# Las excepciones de otro tipo se propagan sin un rollback explícito de este helper.
# @param session Sesión cuyos cambios pendientes se intentan confirmar conjuntamente.
# @return None tras confirmar correctamente los cambios de la sesión.
# @exception HTTPException Código 409 si session.commit lanza IntegrityError, con el motivo nombre ya
# existente.
def _commit_unique(session):
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, "nombre ya existente") from exc


## @brief Resuelve una asignatura y exige que el documento solicitado pertenezca a ella y siga presente.
# @details Primero valida el slug y recupera Course; después busca Document por ID y rechaza
# documentos ajenos o con deleted_at informado. No inspecciona la fuente física ni su hash,
# no comprueba roles y no confirma ni revierte la transacción del llamador.
# @param session Sesión usada para consultar Course y Document.
# @param slug Identificador de la asignatura indicada en la ruta.
# @param document_id Clave primaria entera del documento que debe pertenecer a esa asignatura.
# @return Tupla (course, document) de instancias ORM, con un documento sin baja lógica.
# @exception HTTPException Código 404 si falta la asignatura o el documento no existe, es ajeno o tiene baja
# lógica.
# @exception UnsafePathError Si el slug es inválido; se expone globalmente como HTTP 422.
def _document(session, slug, document_id):
    course = _get_course(session, slug)
    document = session.get(Document, document_id)
    if document is None or document.course_id != course.id or document.deleted_at is not None:
        raise HTTPException(404, "documento vigente no encontrado en la asignatura")
    return course, document


## @brief Reemplaza nombre, descripción y etiquetas de una asignatura y actualiza course.yaml.
# @details BEGIN IMMEDIATE protege la modificación del catálogo y las asociaciones.
# Recorta el nombre, conserva la descripción y sustituye todas las etiquetas, reutilizando las
# existentes por nombre y creando las ausentes; no elimina etiquetas que queden sin asociaciones.
# Escribe name y description en course.yaml mediante reemplazo atómico antes del commit de SQLite.
# El YAML no participa en el rollback: un fallo posterior de persistencia puede dejarlo actualizado
# aunque el cierre de sesión revierta el catálogo. El slug y las rutas del contenido se conservan.
# @param slug Identificador de la asignatura cuyos metadatos se reemplazan.
# @param body CourseUpdate; los campos description y tags omitidos toman sus valores vacíos.
# @param session Sesión que adquiere el bloqueo de escritura y confirma metadatos y etiquetas.
# @param settings Configuración de data_dir para localizar y escribir course.yaml.
# @return Metadatos actualizados con id, slug, name, description, review_group_id y tags como nombres.
# @exception HTTPException Código 403 si el rol no es admin; código 404 si no existe la asignatura.
# @exception UnsafePathError Si el slug o la ruta del YAML son inseguros; se expone como HTTP 422.
# @exception OSError Si falla la escritura del YAML; se expone globalmente como HTTP 503.
# @note PUT /courses/{slug}; rol admin. Un cuerpo inválido produce HTTP 422.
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


## @brief Elimina del catálogo una asignatura vacía y archiva su carpeta si existe.
# @details Bajo BEGIN IMMEDIATE rechaza cualquier Document, Question, Job o GeneratedArtifact
# asociado, incluso histórico. Si hay carpeta, rechaza enlaces simbólicos y archivos distintos
# del course.yaml raíz; permite subdirectorios vacíos. No elimina etiquetas compartidas.
# Mueve la carpeta a archive/courses/<slug>-<uuid> y después borra Course y confirma SQLite.
# Si falla ese commit, ejecuta rollback e intenta devolver la carpeta cuando la carpeta archivada
# existe y la ruta original está libre. La recuperación es compensatoria, no una transacción
# conjunta de disco y base de datos; sus propios errores de filesystem pueden propagarse.
# @param slug Identificador de la asignatura vacía que se desea retirar.
# @param session Sesión que bloquea comprobaciones y borrado, confirma o revierte el catálogo.
# @param settings Configuración de data_dir para resolver las rutas original y de archivo.
# @return Diccionario con deleted igual al slug y archived como ruta relativa a data_dir;
# archived vale None si no había carpeta que mover.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la asignatura;
# 409 si tiene datos asociados, archivos adicionales o enlaces simbólicos dentro de su carpeta.
# @exception UnsafePathError Si alguna ruta no es segura; se expone globalmente como HTTP 422.
# @exception OSError Si falla la inspección, el traslado o la restauración; se expone como HTTP 503.
# @note DELETE /courses/{slug}; rol admin. Archivar fuera de courses evita que rescan recree la asignatura.
@router.delete("/courses/{slug}", dependencies=[Depends(require_role("admin"))])
def delete_course(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    for model in (Document, Question, Job, GeneratedArtifact):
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
        if archived.exists() and not root.exists():
            archived.rename(root)
        raise
    return {"deleted": slug, "archived": str(archived.relative_to(settings.data_dir.resolve())) if archived.exists() else None}


## @brief Lista todas las etiquetas del catálogo ordenadas por nombre.
# @details Incluye etiquetas sin asignaturas asociadas. Es una consulta sin paginación,
# sin escritura y sin commit explícito.
# @param session Sesión de lectura usada para recuperar las etiquetas.
# @return Diccionario con tags, lista de objetos con id entero y name; la lista puede estar vacía.
# @exception HTTPException Código 403 si el rol no es review o admin.
# @note GET /tags; roles review y admin.
@router.get("/tags", dependencies=[Depends(require_role("review"))])
def list_tags(session: Session = Depends(get_session)):
    return {"tags": [{"id": t.id, "name": t.name} for t in session.scalars(select(Tag).order_by(Tag.name))]}


## @brief Consulta la identidad y el nombre de una etiqueta concreta.
# @details Delega la búsqueda y el error de ausencia en _tag; no carga asociaciones de cursos
# ni modifica o confirma registros.
# @param tag_id Identificador entero de la etiqueta solicitada.
# @param session Sesión utilizada para recuperar la entidad Tag.
# @return Diccionario con id y name de la etiqueta encontrada.
# @exception HTTPException Código 403 si el rol no es review/admin; código 404 si no existe la etiqueta.
# @note GET /tags/{tag_id}; roles review y admin.
@router.get("/tags/{tag_id}", dependencies=[Depends(require_role("review"))])
def read_tag(tag_id: int, session: Session = Depends(get_session)):
    tag = _tag(session, tag_id)
    return {"id": tag.id, "name": tag.name}


## @brief Crea una etiqueta global con el nombre recortado.
# @details Añade Tag sin asociarla a cursos y confirma mediante _commit_unique, que revierte
# toda la transacción ante IntegrityError. La unicidad se decide en SQLite, incluyendo carreras
# entre peticiones; no se abre aquí un BEGIN IMMEDIATE explícito.
# @param body TagWrite con un nombre válido antes del strip aplicado por la ruta.
# @param session Sesión donde se añade y confirma la nueva etiqueta.
# @return Diccionario con id asignado por la base de datos y name ya recortado.
# @exception HTTPException Código 403 si el rol no es admin; 409 si la confirmación falla por integridad,
# habitualmente porque ya existe el nombre recortado.
# @note POST /tags; rol admin; respuesta satisfactoria HTTP 201. Un cuerpo inválido produce HTTP 422.
@router.post("/tags", status_code=201, dependencies=[Depends(require_role("admin"))])
def create_tag(body: TagWrite, session: Session = Depends(get_session)):
    tag = Tag(name=body.name.strip())
    session.add(tag)
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


## @brief Renombra una etiqueta existente conservando su identidad y sus asociaciones.
# @details BEGIN IMMEDIATE protege la búsqueda y el reemplazo del nombre por body.name.strip().
# _commit_unique confirma el cambio o revierte la transacción completa ante cualquier IntegrityError.
# Los cursos asociados verán el nuevo nombre porque siguen referenciando la misma etiqueta.
# @param tag_id Identificador entero de la etiqueta que se desea renombrar.
# @param body TagWrite con el nuevo nombre validado antes del recorte.
# @param session Sesión que bloquea, recupera, modifica y confirma la etiqueta.
# @return Diccionario con el mismo id y el nuevo name recortado.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la etiqueta;
# 409 si falla la integridad al confirmar, habitualmente por un nombre ya existente.
# @note PUT /tags/{tag_id}; rol admin. Un cuerpo inválido produce HTTP 422.
@router.put("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def update_tag(tag_id: int, body: TagWrite, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    tag.name = body.name.strip()
    _commit_unique(session)
    return {"id": tag.id, "name": tag.name}


## @brief Borra una etiqueta y sus asociaciones con asignaturas.
# @details BEGIN IMMEDIATE protege la lectura y el borrado; la cascada de course_tags elimina
# únicamente las asociaciones. Conserva asignaturas, preguntas e historial, y confirma todo el
# cambio de base de datos en un commit. No escribe archivos ni aplica _commit_unique.
# @param tag_id Identificador entero de la etiqueta que se desea eliminar.
# @param session Sesión usada para bloquear, eliminar y confirmar la entidad Tag.
# @return Diccionario con deleted igual al identificador entero eliminado.
# @exception HTTPException Código 403 si el rol no es admin; código 404 si no existe la etiqueta.
# @note DELETE /tags/{tag_id}; rol admin.
@router.delete("/tags/{tag_id}", dependencies=[Depends(require_role("admin"))])
def delete_tag(tag_id: int, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    tag = _tag(session, tag_id)
    session.delete(tag)
    session.commit()
    return {"deleted": tag_id}


## @brief Calcula la cobertura repasable de los fragmentos vigentes de una asignatura.
# @details BEGIN mantiene un snapshot coherente para contar fragmentos y sus preguntas.
# Solo entran fragmentos no retirados de documentos sin baja lógica; una pregunta cubre un
# fragmento si es MCQ activa, tiene payload válido con settings y un estado de repaso válido.
# Las preguntas manuales sin chunk no cubren fragmentos. No cambia datos ni confirma la sesión.
# @param slug Identificador de la asignatura cuya cobertura se calcula.
# @param session Sesión de lectura con transacción explícita para las consultas de coverage.
# @param settings Configuración que determina si una MCQ es válida para el recuento.
# @return Diccionario con course_slug, total_chunks, covered_chunks, uncovered_chunks y ratio
# entre 0 y 1, igual a 0.0 si no hay fragmentos; chunks detalla id, document_id, ordinal,
# heading_path y active_questions por fragmento, ordenados por documento, ordinal e ID.
# @exception HTTPException Código 403 si el rol no es review/admin; 404 si no existe la asignatura.
# @exception UnsafePathError Si el slug es inválido; se expone globalmente como HTTP 422.
# @note GET /courses/{slug}/coverage; roles review y admin.
@router.get("/courses/{slug}/coverage", dependencies=[Depends(require_role("review"))])
def course_coverage(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN"))
    course = _get_course(session, slug)
    return {"course_slug": slug, **coverage(session, course.id, settings)}


## @brief Encola hasta n trabajos adicionales de preguntas para los fragmentos de un documento vigente.
# @details BEGIN IMMEDIATE protege la selección y el encolado frente a peticiones concurrentes.
# generate_more prioriza fragmentos no retirados con menor número de MCQ activas repasables,
# usando ordinal e ID como desempate; omite los que ya tienen un generate_chunk pending o claimed
# sin invalidar. Cada trabajo recibe prioridad manual y un snapshot del contexto de generación.
# El límite n cuenta trabajos, no preguntas finales; puede haber menos trabajos si faltan candidatos.
# La ruta confirma todos los trabajos juntos y no ejecuta aquí el generador ni escribe proyecciones.
# @param slug Identificador de la asignatura propietaria del documento.
# @param document_id ID entero de un documento presente y perteneciente a la asignatura.
# @param n Máximo de trabajos adicionales, parámetro de consulta entre 1 y 100; valor por defecto 1.
# @param session Sesión que bloquea la selección y confirma los trabajos creados.
# @param settings Configuración de validez MCQ, prioridad manual y contexto de generación.
# @return Diccionario con enqueued, número real de trabajos nuevos, y job_ids, lista de sus IDs enteros.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la asignatura
# o el documento no existe, pertenece a otro curso o tiene baja lógica.
# @exception UnsafePathError Si el slug es inválido; se expone globalmente como HTTP 422.
# @note POST /courses/{slug}/documents/{document_id}/generate-more; rol admin.
# FastAPI responde HTTP 422 si n no es un entero dentro del intervalo permitido.
@router.post("/courses/{slug}/documents/{document_id}/generate-more", dependencies=[Depends(require_role("admin"))])
def enqueue_more(slug: str, document_id: int, n: int = Query(1, ge=1, le=100),
                 session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    _, document = _document(session, slug, document_id)
    ids = generate_more(session, document, settings, n)
    session.commit()
    return {"enqueued": len(ids), "job_ids": ids}


## @brief Encola un resumen del contenido actual de un documento cuya fuente coincide con el índice.
# @details Bajo BEGIN IMMEDIATE valida la pertenencia y vigencia del documento, lee su Markdown
# como UTF-8 y compara el SHA-256 del texto con document.content_hash. Si difiere, exige actualizar
# antes el índice mediante rescan o subida. La lectura y el hash no bloquean ediciones externas del archivo.
# Busca el artefacto summary del documento para fijar base_revision, o usa cero si aún no existe.
# Crea un Job summarize_document con document_id, content, content_hash, base_revision y language
# en el payload y prioridad manual. El commit confirma solo el trabajo; el resumen se generará después.
# No deduplica solicitudes sucesivas ni escribe el artefacto durante esta petición.
# @param slug Identificador de la asignatura propietaria de la fuente.
# @param document_id ID entero del documento vigente cuyo Markdown se resume.
# @param session Sesión que bloquea el catálogo, consulta la revisión base y confirma el trabajo.
# @param settings Configuración de data_dir y prioridad de los trabajos manuales.
# @return Diccionario con job_id, identificador entero del trabajo de resumen creado.
# @exception HTTPException Código 403 si el rol no es admin; 404 si falta la asignatura
# o el documento no es vigente en ella; 409 si el hash del Markdown difiere del registrado.
# @exception UnsafePathError Si el slug o la ruta de la fuente no son seguros; se expone como HTTP 422.
# @exception OSError Si falta la fuente o no puede leerse; se expone globalmente como HTTP 503.
# @exception UnicodeError Si el archivo no puede decodificarse como UTF-8; la ruta no lo traduce localmente.
# @note POST /courses/{slug}/documents/{document_id}/summarize; rol admin.
@router.post("/courses/{slug}/documents/{document_id}/summarize", dependencies=[Depends(require_role("admin"))])
def summarize(slug: str, document_id: int, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    course, document = _document(session, slug, document_id)
    content = course_path(settings, slug, document.relative_path).read_text(encoding="utf-8")
    if hashlib.sha256(content.encode()).hexdigest() != document.content_hash:
        raise HTTPException(409, "el Markdown cambió; ejecuta rescan o súbelo antes de resumir")
    artifact = session.scalar(select(GeneratedArtifact).where(GeneratedArtifact.course_id == course.id,
        GeneratedArtifact.kind == "summary", GeneratedArtifact.document_id == document.id))
    job = Job(type="summarize_document", course_id=course.id, priority=settings.priority_manual,
              payload={"document_id": document.id, "content": content, "content_hash": document.content_hash,
                       "base_revision": artifact.revision if artifact else 0, "language": document.language})
    session.add(job)
    session.commit()
    return {"job_id": job.id}


## @brief Encola una actualización del scratchpad basada en los resúmenes registrados de una asignatura.
# @details BEGIN IMMEDIATE protege el snapshot de GeneratedArtifact leído por ID.
# previous y revision toman el contenido y la revisión del primer scratchpad encontrado, o cadena
# vacía y cero. source_versions identifica cada resumen por artifact_id y revision; summaries
# incorpora document_id y content de todos los artefactos summary del curso, sin filtrar la vigencia
# del documento. El payload conserva también scratchpad y base_revision para validar resultados posteriores.
# Crea y confirma un Job update_scratchpad con prioridad manual; no genera ni publica el texto aquí.
# No deduplica llamadas sucesivas y permite encolar aunque no haya resúmenes.
# @param slug Identificador de la asignatura cuyo scratchpad se desea actualizar.
# @param session Sesión que bloquea la lectura de las revisiones y confirma el nuevo trabajo.
# @param settings Configuración de la prioridad manual asignada al trabajo.
# @return Diccionario con job_id, identificador entero del trabajo update_scratchpad creado.
# @exception HTTPException Código 403 si el rol no es admin; código 404 si no existe la asignatura.
# @exception UnsafePathError Si el slug es inválido; se expone globalmente como HTTP 422.
# @note POST /courses/{slug}/scratchpad; rol admin. El receptor del resultado comprueba las revisiones
# de salida y fuentes antes de aceptar un contenido que pudiera haber quedado obsoleto.
@router.post("/courses/{slug}/scratchpad", dependencies=[Depends(require_role("admin"))])
def scratchpad(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    from ..services.artifacts import source_versions
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    artifacts = list(session.scalars(select(GeneratedArtifact).where(GeneratedArtifact.course_id == course.id).order_by(GeneratedArtifact.id)))
    previous = next((a.content for a in artifacts if a.kind == "scratchpad"), "")
    revision = next((a.revision for a in artifacts if a.kind == "scratchpad"), 0)
    job = Job(type="update_scratchpad", course_id=course.id, priority=settings.priority_manual,
              payload={"scratchpad": previous, "base_revision": revision,
                       "source_versions": source_versions(session, course.id),
                       "summaries": [{"document_id": a.document_id, "content": a.content} for a in artifacts if a.kind == "summary"]})
    session.add(job)
    session.commit()
    return {"job_id": job.id}


## @brief Reintenta manualmente la vectorización y deduplicación de preguntas activas pendientes.
# @details BEGIN IMMEDIATE abarca la selección por created_at/ID, los vectores, las decisiones
# de deduplicación y los trabajos de juez creados por retry_questions. limit acota las candidatas
# MCQ activas con embedded_at vacío; las de payload inválido se omiten. Un vector ya existente
# solo repara su marcador y no incrementa embedded. El resto se envía en lote al embedder.
# Si devuelve None, las preguntas enviadas se cuentan como pending y la petición confirma los
# cambios posibles. Con vectores disponibles se insertan los aceptados, se suspenden duplicados
# con decisión auditable o se encola judge_dedup en la banda que requiere arbitraje.
# Las suspensiones conservan progreso y solicitan proyecciones publicadas tras el commit;
# una publicación fallida queda marcada para reparación. La llamada remota no participa en el rollback.
# @param limit Máximo de candidatas consultadas, entero entre 1 y 500; valor por defecto 100.
# @param session Sesión que mantiene el bloqueo durante el reintento y confirma sus cambios juntos.
# @param settings Configuración de validez MCQ, bandas de deduplicación y prioridad del juez.
# @param embedder Cliente que recibe los enunciados pendientes y devuelve vectores o None si no están
# disponibles.
# @return Diccionario con embedded, número de vectores nuevos aceptados; suspended, suspensiones por
# duplicado; judged, trabajos de arbitraje encolados; y pending, preguntas aún sin vector por
# indisponibilidad.
# Los contadores no incluyen las candidatas inválidas ni los marcadores reparados para vectores existentes.
# @exception HTTPException Código 403 si el rol no es admin.
# @note POST /admin/embeddings/retry; rol admin. FastAPI responde HTTP 422 si limit no cumple sus límites.
@router.post("/admin/embeddings/retry", dependencies=[Depends(require_role("admin"))])
def retry_embeddings(limit: int = Query(100, ge=1, le=500), session: Session = Depends(get_session),
                     settings: Settings = Depends(get_settings), embedder: EmbeddingClient = Depends(get_embedder)):
    from ..services.pending_embeddings import retry_questions
    session.execute(text("BEGIN IMMEDIATE"))
    outcome = retry_questions(session, settings, embedder, limit)
    session.commit()
    return outcome


## @brief Activa o suspende administrativamente una pregunta conservando su contenido e historial.
# @details BEGIN IMMEDIATE protege la consulta y el cambio. Para activar exige una fuente
# indexada vigente del mismo curso y un fragmento no retirado si lo hay; no compara el archivo
# físico. Rechaza decisiones invalid, duplicate o dropped sin revertir, tipos distintos de mcq
# y payloads que incumplan validate_mcq. Suspender no requiere esas comprobaciones.
# Siempre fija source_suspended=False para registrar que el estado es una decisión manual,
# incluso si no cambia status. Al activar reconstruye estados de repaso ausentes mediante scheduler,
# sin sobrescribir los existentes; un ValueError de reconstrucción se presenta como conflicto.
# Solo si cambia status y existe documento asociado solicita su proyección; el commit confirma
# SQLite y la publicación se intenta después, con marca reparable si falla. El disco y SQLite
# no forman una transacción conjunta. Los errores previos al commit dejan la reversión al cierre de sesión.
# @param question_id Identificador de pregunta buscado como cadena exacta, sin normalización UUID en la ruta.
# @param body QuestionStatusWrite con el estado solicitado, active o suspended.
# @param session Sesión que bloquea, valida, modifica y confirma el estado administrativo.
# @param settings Configuración para validar el payload MCQ y localizar la proyección documental.
# @param scheduler Planificador usado al reconstruir los estados de repaso ausentes en una activación.
# @return Diccionario con question_id y status, estado persistido tras la operación.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la pregunta;
# 409 al activar con fuente no vigente, decisiones negativas del juez pendientes de reversión,
# tipo no repasable, MCQ inválida o un ValueError al reparar el estado de repaso.
# @exception UnsafePathError Si la ruta de proyección no es segura; se expone globalmente como HTTP 422.
# @note PUT /admin/questions/{question_id}/status; rol admin. Un estado distinto de los dos literales
# admitidos produce HTTP 422 al validar el cuerpo. Las decisiones del juez se revierten por su propia ruta.
@router.put("/admin/questions/{question_id}/status", dependencies=[Depends(require_role("admin"))])
def set_question_status(question_id: str, body: QuestionStatusWrite, session: Session = Depends(get_session),
                        settings: Settings = Depends(get_settings), scheduler: Scheduler = Depends(get_scheduler)):
    session.execute(text("BEGIN IMMEDIATE"))
    question = session.get(Question, question_id)
    if question is None:
        raise HTTPException(404, "pregunta desconocida")
    if body.status == "active":
        if not question_source_is_current(session, question):
            raise HTTPException(409, "origen no vigente; no se reactiva")
        if session.scalar(select(JudgeDecision.id).where(JudgeDecision.question_id == question_id,
            JudgeDecision.verdict.in_(SUSPENDING_VERDICTS), JudgeDecision.reverted.is_(False)).limit(1)):
            raise HTTPException(409, "revierte primero las decisiones negativas del juez")
        try:
            if question.type != "mcq":
                raise ValueError("tipo no repasable")
            validate_mcq(question.payload, settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    changed = question.status != body.status
    question.status, question.source_suspended = body.status, False
    if body.status == "active":
        try:
            repair_question_states(session, scheduler, [question_id])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    document = question_document(session, question)
    if changed and document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"question_id": question_id, "status": question.status}


## @brief Borra una pregunta sin historial protegido e invalida los trabajos que la referencian.
# @details BEGIN IMMEDIATE protege la comprobación del historial y el borrado. Rechaza estados
# con reps mayor que cero, cualquier ReviewLog y cualquier JudgeDecision que la referencie como
# pregunta principal o relacionada; en esos casos exige usar suspensión. Un estado sin repasos
# por sí solo no impide la eliminación.
# Recorre trabajos pending, claimed o failed de cualquier curso y, si el payload la referencia
# en question_id o related_question_id, los marca failed, registra invalidated_at y el motivo
# de eliminación y vacía lease_expires_at para impedir resultados tardíos aceptables.
# Elimina la pregunta, hace flush y solicita la proyección si existe un documento asociado.
# Un commit confirma borrado e invalidaciones juntos; la proyección se publica después y queda
# marcada para reparación si falla. Los errores anteriores dejan la transacción pendiente al cierre de sesión.
# @param question_id Identificador de la pregunta como cadena exacta, sin normalización UUID en la ruta.
# @param session Sesión que bloquea, comprueba el historial, invalida trabajos y confirma el borrado.
# @param settings Configuración utilizada para resolver y programar la proyección del documento de origen.
# @return Diccionario con deleted igual al identificador de la pregunta eliminada.
# @exception HTTPException Código 403 si el rol no es admin; 404 si no existe la pregunta;
# 409 si hay progreso de repaso, logs o decisiones del juez que protegen su historial.
# @exception UnsafePathError Si la ruta de proyección no es segura; se expone globalmente como HTTP 422.
# @note DELETE /admin/questions/{question_id}; rol admin. El borrado y sus efectos en SQLite
# son atómicos; la publicación de archivos se realiza fuera de esa transacción.
@router.delete("/admin/questions/{question_id}", dependencies=[Depends(require_role("admin"))])
def delete_question(question_id: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    session.execute(text("BEGIN IMMEDIATE"))
    question = session.get(Question, question_id)
    if question is None:
        raise HTTPException(404, "pregunta desconocida")
    state = session.get(QuestionState, question_id)
    if ((state is not None and state.reps > 0)
        or session.scalar(select(ReviewLog.id).where(ReviewLog.question_id == question_id).limit(1))
        or session.scalar(select(JudgeDecision.id).where((JudgeDecision.question_id == question_id) | (JudgeDecision.related_question_id == question_id)).limit(1))):
        raise HTTPException(409, "pregunta con historial; usa suspensión")
    document = question_document(session, question)
    for job in session.scalars(select(Job).where(Job.status.in_(["pending", "claimed", "failed"]))):
        if question_id in (job.payload.get("question_id"), job.payload.get("related_question_id")):
            job.status, job.invalidated_at, job.error = "failed", utcnow(), "pregunta eliminada"
            job.lease_expires_at = None
    session.delete(question)
    session.flush()
    if document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"deleted": question_id}
