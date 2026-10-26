## @file operations.py
# @brief Actualiza asignaturas, etiquetas y estados de preguntas, y encola trabajos manuales.
# @note Las consultas admiten review/admin y las mutaciones requieren admin.
# El middleware responde 401 por token ausente o desconocido; require_role responde 403
# por rol insuficiente. FastAPI responde 422 por cuerpos o parámetros inválidos.
# Los manejadores globales traducen UnsafePathError a HTTP 422 y OSError no capturados a HTTP 503.
# get_session cierra la sesión y revierte las transacciones pendientes.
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


## @brief Valida el estado solicitado para activar o suspender una pregunta.
class QuestionStatusWrite(BaseModel):
    ## @brief Estado obligatorio: active o suspended; no admite stale.
    status: Literal["active", "suspended"]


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


## @brief Encola un resumen del Markdown de un documento vigente si coincide con el índice.
# @details Usa BEGIN IMMEDIATE y lee la fuente como UTF-8. Guarda document_id, content,
# content_hash, base_revision y language en un Job summarize_document con prioridad manual.
# base_revision toma la revisión del resumen existente o cero si no lo hay.
# @param slug Identificador de la asignatura propietaria de la fuente.
# @param document_id ID entero del documento que se resume.
# @param session Sesión que bloquea el catálogo y confirma el trabajo.
# @param settings Configuración de data_dir y prioridad manual.
# @return Diccionario con job_id, ID entero del trabajo creado.
# @exception HTTPException HTTP 404 si falta la asignatura o el documento no es vigente en ella;
# 409 si el SHA-256 del texto difiere de document.content_hash y requiere rescan o una nueva subida.
# @exception UnsafePathError Si el slug o la ruta de la fuente no son seguros.
# @exception OSError Si falta la fuente o no puede leerse.
# @exception UnicodeError Si la fuente no puede decodificarse como UTF-8.
# @note POST /courses/{slug}/documents/{document_id}/summarize; rol admin.
# Cada llamada crea un trabajo; la lectura no impide ediciones externas de la fuente.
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


## @brief Encola una actualización del scratchpad con los resúmenes registrados de la asignatura.
# @details Usa BEGIN IMMEDIATE y crea un Job update_scratchpad con prioridad manual.
# Incluye todos los artefactos summary del curso, aunque su documento tenga baja lógica.
# @param slug Identificador de la asignatura.
# @param session Sesión que bloquea la lectura de revisiones y confirma el trabajo.
# @param settings Configuración de la prioridad manual.
# @return Diccionario con job_id, ID entero del trabajo creado.
# @exception HTTPException HTTP 404 si la asignatura no existe.
# @exception UnsafePathError Si el slug es inválido.
# @note POST /courses/{slug}/scratchpad; rol admin. Cada llamada crea un trabajo,
# incluso sin resúmenes; las revisiones guardadas permiten detectar resultados obsoletos.
@router.post("/courses/{slug}/scratchpad", dependencies=[Depends(require_role("admin"))])
def scratchpad(slug: str, session: Session = Depends(get_session), settings: Settings = Depends(get_settings)):
    from ..services.artifacts import source_versions
    session.execute(text("BEGIN IMMEDIATE"))
    course = _get_course(session, slug)
    artifacts = list(session.scalars(select(GeneratedArtifact).where(GeneratedArtifact.course_id == course.id).order_by(GeneratedArtifact.id)))
    # Recuperamos previous y revision del primer scratchpad, o texto vacío y cero si falta.
    previous = next((a.content for a in artifacts if a.kind == "scratchpad"), "")
    revision = next((a.revision for a in artifacts if a.kind == "scratchpad"), 0)
    # Guardamos source_versions (artifact_id y revision) para comprobar cambios en los resúmenes.
    job = Job(type="update_scratchpad", course_id=course.id, priority=settings.priority_manual,
              payload={"scratchpad": previous, "base_revision": revision,
                       "source_versions": source_versions(session, course.id),
                       "summaries": [{"document_id": a.document_id, "content": a.content} for a in artifacts if a.kind == "summary"]})
    session.add(job)
    session.commit()
    return {"job_id": job.id}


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
    session.commit()
    return outcome


## @brief Activa o suspende una pregunta conservando su contenido e historial.
# @details Usa BEGIN IMMEDIATE. Activar exige fuente indexada vigente del mismo curso,
# fragmento no retirado si lo hay, tipo mcq y payload válido; rechaza decisiones invalid,
# duplicate o dropped sin revertir. Suspender no requiere estas comprobaciones.
# @param question_id ID de pregunta como cadena exacta, sin normalizar el UUID.
# @param body Estado solicitado, active o suspended.
# @param session Sesión que bloquea y confirma el cambio de estado.
# @param settings Configuración de validación MCQ y rutas de proyección.
# @param scheduler Planificador para reconstruir los estados de repaso ausentes al activar.
# @return Diccionario con question_id y status, estado guardado.
# @exception HTTPException HTTP 404 si falta la pregunta; 409 al activar con fuente no vigente,
# decisión negativa sin revertir, tipo no repasable, MCQ inválida o ValueError al reparar el repaso.
# @exception UnsafePathError Si la ruta de proyección no es segura.
# @note PUT /admin/questions/{question_id}/status; rol admin. La vigencia se comprueba en el índice,
# sin comparar el archivo físico. Si cambia status y hay documento, programa su proyección
# tras el commit, con marca de reparación si falla.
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
    # Marcamos la decisión como manual con source_suspended=False, aunque status no cambie.
    question.status, question.source_suspended = body.status, False
    if body.status == "active":
        try:
            # Reconstruimos los estados ausentes sin sobrescribir los existentes.
            repair_question_states(session, scheduler, [question_id])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    document = question_document(session, question)
    if changed and document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"question_id": question_id, "status": question.status}


## @brief Elimina una pregunta sin historial protegido e invalida los trabajos que la referencian.
# @details Usa BEGIN IMMEDIATE y rechaza estados con reps mayor que cero, cualquier ReviewLog
# o JudgeDecision que la cite como pregunta principal o relacionada; un estado sin repasos no impide
# el borrado. Invalida trabajos pending, claimed o failed de cualquier curso que la referencien
# en question_id o related_question_id. Confirma el borrado y las invalidaciones juntos.
# @param question_id ID de pregunta como cadena exacta, sin normalizar el UUID.
# @param session Sesión que bloquea, comprueba el historial y confirma el borrado.
# @param settings Configuración de rutas para programar la proyección del documento de origen.
# @return Diccionario con deleted igual al ID eliminado.
# @exception HTTPException HTTP 404 si falta la pregunta; 409 si tiene repasos, logs
# o decisiones del juez que protegen su historial y requieren usar suspensión.
# @exception UnsafePathError Si la ruta de proyección no es segura.
# @note DELETE /admin/questions/{question_id}; rol admin. Si hay documento asociado, publica
# su proyección tras el commit y la deja marcada para reparación si falla.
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
            # Invalidamos el trabajo y vaciamos lease_expires_at para rechazar resultados tardíos.
            job.status, job.invalidated_at, job.error = "failed", utcnow(), "pregunta eliminada"
            job.lease_expires_at = None
    session.delete(question)
    session.flush()
    if document is not None:
        project_document_questions(session, document, settings)
    session.commit()
    return {"deleted": question_id}
