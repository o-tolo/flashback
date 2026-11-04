## @file projection.py
# @brief Exporta preguntas a Markdown editable y aplica su sincronización manual.
# @details Exporta desde la base de datos e importa solo el frontmatter YAML.
# Conserva los UUID y los estados de repaso; suspende las preguntas ausentes sin borrarlas.
# @note Confirma projection_dirty en SQLite antes de publicar el archivo.
# El rollback descarta las intenciones en memoria; las publicaciones fallidas se pueden reintentar.
"""Proyección de preguntas a Markdown, solo de lectura (D16).

Cada documento con preguntas activas se proyecta a
`output/questions/<id>/<documento>-questions.md`. No hay sincronización
inversa: el usuario no edita preguntas, las marca desde la app (N22).

SQLite y filesystem no comparten transacción. La marca persistente dirty se
confirma antes de publicar y solo se limpia después de un rename atómico.
"""

import logging
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy import event, or_, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import Settings
from ..models import Document, DocumentChunk, Question
from .paths import course_path

## @brief Define output/questions como ruta relativa de las proyecciones del curso.
# @note Los constructores de rutas de este módulo usan el prefijo literal, sin consultar esta constante.
QUESTIONS_SUBDIR = Path("output") / "questions"
## @brief Registra avisos y excepciones al publicar o reparar proyecciones.
logger = logging.getLogger(__name__)


## @brief Resuelve la ruta de proyección en el directorio del documento.
# @details Forma output/questions/<id>/<stem>-questions.md dentro del curso;
# stem procede de document.relative_path y el ID separa documentos homónimos.
# course_path comprueba el confinamiento y rechaza enlaces simbólicos internos.
# @param document Documento persistido con ID, ruta relativa y relación course disponibles.
# @param settings Configuración de DATA_DIR.
# @return Path absoluto validado, exista o no el archivo.
# @exception UnsafePathError Si el slug o la ruta incumplen las reglas del almacén.
def projection_path(document: Document, settings: Settings) -> Path:
    stem = Path(document.relative_path).stem
    return course_path(settings, document.course.slug,
                       f"output/questions/{document.id}/{stem}-questions.md")


## @brief Recupera las preguntas del documento, incluidas las de fragmentos retirados.
# @details Selecciona por source_document_id o por chunk_id de cualquiera de sus fragmentos,
# sin filtrar por estado de pregunta ni por deleted_at.
# @param session Sesión que ejecuta la consulta.
# @param document Documento persistido que delimita las asociaciones.
# @return Lista de Question ordenada por created_at e id, sin duplicar filas.
# @exception SQLAlchemyError Si falla la consulta o un autoflush previo.
def document_questions(session: Session, document: Document) -> list[Question]:
    return list(session.scalars(select(Question).where(or_(
        Question.source_document_id == document.id,
        Question.chunk_id.in_(select(DocumentChunk.id).where(DocumentChunk.document_id == document.id)),
    )).order_by(Question.created_at, Question.id)))


## @brief Prepara el bloque de una pregunta para el frontmatter.
# @details Incluye id, type, chunk_id y el contenido del payload. Usa cadena vacía
# para textos ausentes y lista vacía para distractors ausente.
# @param question Pregunta con identidad, tipo, fragmento de origen y payload disponibles.
# @return Diccionario de exportación que referencia la lista de distractores sin copiarla.
# @note chunk_id es informativo: la sincronización no lo adopta del archivo.
def _question_block(question: Question) -> dict:
    return {
        "id": question.id,
        "type": question.type,
        "chunk_id": question.chunk_id,
        "statement": question.payload.get("statement", ""),
        "answer": question.payload.get("answer", ""),
        "distractors": question.payload.get("distractors", []),
        "explanation": question.payload.get("explanation", ""),
    }


## @brief Genera el Markdown de la proyección con las preguntas activas.
# @details Serializa document y questions en YAML con Unicode y construye el cuerpo
# legible con enunciado, respuesta, distractores y explicación opcional.
# @param session Sesión que consulta las preguntas.
# @param document Documento cuya ruta identifica la proyección y encabeza el cuerpo.
# @return Markdown con frontmatter delimitado y cuerpo legible, incluso sin preguntas activas.
# @exception SQLAlchemyError Si falla la consulta de preguntas o un autoflush asociado.
# @exception YAMLError Si SafeDumper no puede serializar el frontmatter.
# @note La sincronización solo importa el frontmatter; los estados de repaso no se exportan.
def _render(session: Session, document: Document) -> str:
    # Seleccionamos las preguntas activas para el YAML y el cuerpo legible.
    questions = [q for q in document_questions(session, document) if q.status == "active"]
    frontmatter = {"document": document.relative_path, "questions": [_question_block(q) for q in questions]}
    body_lines = [f"# Preguntas de {document.relative_path}", ""]
    for q in questions:
        body_lines.append(f"## {q.payload.get('statement', '')}")
        body_lines.append(f"- **Respuesta**: {q.payload.get('answer', '')}")
        for d in q.payload.get("distractors", []):
            body_lines.append(f"- {d}")
        if q.payload.get("explanation"):
            body_lines.append(f"- _{q.payload['explanation']}_")
        body_lines.append("")
    return "---\n" + yaml.safe_dump(frontmatter, allow_unicode=True) + "---\n\n" + "\n".join(body_lines)


## @brief Publica contenido UTF-8 mediante un temporal y un reemplazo atómico.
# @details Crea el directorio padre y el temporal en ese mismo directorio.
# Escribe, vacía y sincroniza el contenido con fsync antes de os.replace;
# finally elimina el temporal si queda algún resto.
# @param path Ruta validada del archivo que se creará o sustituirá.
# @param content Contenido completo que se codifica en UTF-8.
# @exception OSError Si falla la creación, escritura, fsync, reemplazo o limpieza.
# @exception UnicodeEncodeError Si content no puede codificarse en UTF-8.
# @note No sincroniza el directorio tras el reemplazo. Un fallo de limpieza puede
# propagar un error aunque el destino ya esté publicado.
def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # Creamos el temporal junto al destino para reemplazarlo en el mismo sistema de archivos.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


## @brief Reintenta publicar las proyecciones pendientes con sesiones independientes.
# @details Selecciona IDs con projection_dirty y aplica el filtro document_ids.
# Cada documento usa BEGIN IMMEDIATE y su propio commit. Los OSError y ValueError
# de publicación conservan dirty y se guardan en projection_error; otros errores se propagan.
# @param bind Engine o Connection de SQLAlchemy para las sesiones nuevas.
# @param settings Configuración de las rutas de proyección.
# @param document_ids IDs permitidos; None admite todos los pendientes y [] ninguno.
# @return Contadores projected y failed; omite candidatos desaparecidos o ya limpios.
# @exception SQLAlchemyError Si falla la selección, el bloqueo, la carga o el commit.
# @exception YAMLError Si falla el renderizado con un error distinto de OSError o ValueError.
# @note Si el commit falla tras os.replace, el archivo puede estar actualizado y dirty
# seguir persistente. El reintento publica desde SQLite; otras sesiones pueden conservar datos obsoletos.
def repair_projections(bind, settings: Settings, document_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    # Recuperamos los IDs pendientes antes de abrir una sesión por documento.
    with Session(bind=bind) as session:
        ids = list(session.scalars(select(Document.id).where(Document.projection_dirty.is_(True))))
    for document_id in ids:
        if document_ids is not None and document_id not in document_ids:
            continue
        with Session(bind=bind) as session:
            # Reservamos la escritura para exportar un estado coherente de SQLite.
            session.execute(text("BEGIN IMMEDIATE"))
            document = session.get(Document, document_id)
            # Comprobamos de nuevo la existencia y dirty bajo el bloqueo de escritura.
            if document is None or not document.projection_dirty:
                continue
            try:
                _atomic_write(projection_path(document, settings), _render(session, document))
            except (OSError, ValueError) as exc:
                # Guardamos el fallo y conservamos dirty para reintentar.
                document.projection_error = str(exc)
                stats["failed"] += 1
                logger.warning("Proyección pendiente para documento %s: %s", document_id, exc)
            else:
                # Limpiamos dirty y el error después de publicar el archivo.
                document.projection_dirty = False
                document.projection_error = None
                stats["projected"] += 1
            session.commit()
    return stats


## @brief Publica las proyecciones programadas al confirmar el commit exterior.
# @details Conserva las intenciones durante un commit anidado. En el exterior,
# consume question_projections de session.info e intenta reparar cada documento
# con su configuración y sesiones nuevas.
# @param session Sesión que emite after_commit y contiene las intenciones pendientes.
# @note Captura y registra las excepciones de cada reparación: el commit original
# ya ocurrió y dirty permite reintentar. Las reparaciones hacen sus propios commits.
def _after_commit(session: Session) -> None:
    # Esperamos al commit exterior para consumir las intenciones.
    if session.in_nested_transaction():
        return
    pending = session.info.pop("question_projections", {})
    for document_id, settings in pending.items():
        try:
            # Reparamos con sesiones nuevas para leer el estado ya confirmado.
            repair_projections(session.get_bind(), settings, [document_id])
        except Exception:
            # Registramos el fallo; dirty permite reintentar incluso tras reiniciar.
            logger.exception("No se pudo publicar la proyección del documento %s", document_id)


## @brief Descarta las intenciones en memoria al recibir un rollback.
# @details Retira question_projections de session.info tanto en rollback exterior como anidado.
# @param session Sesión que emite after_rollback.
# @note Conserva los archivos y las marcas dirty ya confirmadas en otras transacciones.
def _after_rollback(session: Session) -> None:
    session.info.pop("question_projections", None)


## @brief Programa una proyección reparable para publicarla después del commit.
# @details Marca projection_dirty y guarda settings por document.id en question_projections.
# Repetir la llamada sustituye esa configuración; los callbacks se registran una vez por sesión.
# @param session Sesión que confirmará la intención antes de publicar.
# @param document Documento persistido y asociado a la sesión.
# @param settings Configuración de rutas para la publicación posterior.
# @return Path validado del destino, que todavía puede faltar o estar desactualizado.
# @exception UnsafePathError Si la ruta incumple el confinamiento; la intención ya puede estar registrada.
# @exception InvalidRequestError Si flag_modified no puede marcar projection_dirty.
# @note Deja el commit al llamador. El rollback descarta las intenciones en memoria;
# el commit exterior intenta publicar con otra sesión, por lo que esta instancia puede conservar dirty=True.
def project_document_questions(session: Session, document: Document, settings: Settings) -> Path:
    """Programa una proyección reparable; solo publica después del commit."""
    document.projection_dirty = True
    # Forzamos el seguimiento de projection_dirty aunque ya valga True en esta instancia.
    flag_modified(document, "projection_dirty")
    # Guardamos una intención por documento con su configuración más reciente.
    session.info.setdefault("question_projections", {})[document.id] = settings
    if not session.info.get("question_projection_events"):
        # Registramos los callbacks una sola vez por sesión.
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_rollback", _after_rollback)
        session.info["question_projection_events"] = True
    return projection_path(document, settings)

