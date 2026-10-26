## @file projection.py
# @brief Exporta preguntas a Markdown editable y aplica su sincronización manual.
# @details Exporta desde la base de datos e importa solo el frontmatter YAML.
# Conserva los UUID y los estados de repaso; suspende las preguntas ausentes sin borrarlas.
# @note Confirma projection_dirty en SQLite antes de publicar el archivo.
# El rollback descarta las intenciones en memoria; las publicaciones fallidas se pueden reintentar.
"""Proyección a disco editable (decisión 16).

Cada documento con preguntas activas se proyecta a
`output/questions/<id>/<documento>-questions.md`: frontmatter YAML con la lista
completa de preguntas (UUID + payload + fragmento de origen) y un cuerpo
legible. La sync inversa es SOLO manual (endpoint), nunca watcher:
- UUID conocido con texto distinto → actualizar solo el payload.
- UUID desconocido → importar como pregunta manual (chunk_id NULL).
- Pregunta en BD sin bloque en el archivo → suspender, nunca borrar.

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
from .mcq import MCQValidationError, validate_mcq
from .questions import create_reviewable_question
from .paths import course_path

## @brief Define output/questions como ruta relativa de las proyecciones del curso.
# @note Los constructores de rutas de este módulo usan el prefijo literal, sin consultar esta constante.
QUESTIONS_SUBDIR = Path("output") / "questions"
## @brief Registra avisos y excepciones al publicar o reparar proyecciones.
logger = logging.getLogger(__name__)


## @brief Señala una proyección inválida para la sincronización.
# @details Especializa ValueError para errores de lectura, estructura, identidad,
# payload MCQ, proyección pendiente o pertenencia de UUID.
class ProjectionValidationError(ValueError):
    pass


## @brief Carga YAML con SafeLoader y rechaza claves duplicadas o sin hash.
# @details Comprueba la unicidad después de expandir las fusiones YAML para evitar sobrescrituras.
class _UniqueKeyLoader(yaml.SafeLoader):
    ## @brief Construye un mapa YAML tras comprobar que sus claves son únicas y admiten hash.
    # @details Compara las claves ya construidas y traduce los TypeError del conjunto
    # seen a ProjectionValidationError.
    # @param self Cargador que construye las claves y el mapa.
    # @param node Nodo YAML de pares clave-valor; flatten_mapping puede modificarlo.
    # @param deep Indicador de construcción profunda, transmitido a SafeLoader; False por defecto.
    # @return Diccionario construido por SafeLoader.
    # @exception ProjectionValidationError Si una clave se repite tras expandir fusiones o no admite hash.
    # @exception YAMLError Si la expansión o la construcción encuentra nodos inválidos.
    def construct_mapping(self, node, deep=False):
        # Expandimos las fusiones antes de comprobar las claves.
        self.flatten_mapping(node)
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in seen:
                    raise ProjectionValidationError(f"clave YAML duplicada: {key}")
                seen.add(key)
            except TypeError as exc:
                raise ProjectionValidationError("clave YAML inválida") from exc
        return super().construct_mapping(node, deep=deep)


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


## @brief Resuelve la ruta antigua de proyección, sin subdirectorio por ID.
# @details Forma output/questions/<stem>-questions.md dentro del curso.
# Los documentos homónimos pueden compartirla: al leer hay que comprobar el campo document.
# @param document Documento cuyo curso y ruta de origen determinan el destino.
# @param settings Configuración del almacén.
# @return Path absoluto validado, sin comprobar su existencia.
# @exception UnsafePathError Si el curso o la ruta incumplen las restricciones del almacén.
# @note Se usa como alternativa cuando falta el archivo actual; no migra el antiguo.
def _legacy_path(document: Document, settings: Settings) -> Path:
    return course_path(settings, document.course.slug, f"output/questions/{Path(document.relative_path).stem}-questions.md")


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


## @brief Lee y valida el frontmatter de una proyección editable.
# @details Busca la ruta con ID y, si falta, la heredada. Si ambas faltan devuelve None
# antes de comprobar dirty; si hay archivo pendiente de proyección, lo rechaza.
# Exige YAML delimitado al principio, document igual a la ruta de origen y questions
# como lista de mapas. Acepta una lista vacía y combina cada bloque con su payload MCQ validado.
# @param document Documento cuya ruta, curso, ID y projection_dirty delimitan la lectura.
# @param settings Configuración de rutas y validación MCQ.
# @return Bloques con UUID canónico y payload normalizado, o None si no hay archivo.
# @exception ProjectionValidationError Si la ruta actual es inválida, la proyección está pendiente,
# el frontmatter falta o es ilegible, hay claves repetidas, document ajeno, estructura incorrecta,
# UUID inválido o repetido, o payload MCQ no válido.
# @exception UnsafePathError Si la ruta heredada es inválida; se calcula fuera de la traducción de errores.
# @exception OSError Si falla una comprobación de existencia fuera del bloque de lectura.
# @note Ignora el cuerpo Markdown y conserva claves adicionales como chunk_id,
# sin adoptarlas como procedencia ni modificar la base de datos.
def read_document_questions(document: Document, settings: Settings) -> list[dict] | None:
    try:
        path = projection_path(document, settings)
    except ValueError as exc:
        raise ProjectionValidationError(str(exc)) from exc
    if not path.exists():
        # Consultamos la ruta antigua si falta el archivo con ID.
        path = _legacy_path(document, settings)
    if not path.exists():
        return None
    if document.projection_dirty:
        # Rechazamos la proyección pendiente antes de leer su contenido.
        raise ProjectionValidationError("proyección pendiente: repárala antes de sincronizar")
    try:
        content = path.read_text(encoding="utf-8")
        # Extraemos solo el frontmatter inicial para validar las ediciones.
        match = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", content, re.S | re.M)
        if match is None:
            raise ProjectionValidationError("frontmatter YAML ausente o sin cierre")
        data = yaml.load(match.group(1), Loader=_UniqueKeyLoader)
    except (yaml.YAMLError, UnicodeError, OSError) as exc:
        raise ProjectionValidationError(f"frontmatter ilegible: {path.name}") from exc
    if not isinstance(data, dict) or data.get("document") != document.relative_path:
        raise ProjectionValidationError("frontmatter no corresponde al documento; revisa archivos antiguos homónimos")
    if not isinstance(data.get("questions"), list):
        raise ProjectionValidationError("questions debe ser una lista")
    blocks, seen = [], set()
    for block in data["questions"]:
        if not isinstance(block, dict):
            raise ProjectionValidationError("bloque de pregunta inválido")
        try:
            question_id = str(UUID(block["id"]))
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            raise ProjectionValidationError("UUID de pregunta inválido") from exc
        # Comprobamos los duplicados después de canonizar cada UUID.
        if question_id in seen:
            raise ProjectionValidationError(f"UUID duplicado: {question_id}")
        seen.add(question_id)
        blocks.append({**block, **_validated_payload(block, settings), "id": question_id})
    return blocks


## @brief Sincroniza manualmente las preguntas en la transacción del llamador.
# @details Con blocks=None lee el archivo; si falta devuelve contadores a cero.
# Una lista vacía suspende las preguntas activas asociadas. Para UUID asociados,
# actualiza payload y source_document_id, conservando tipo, chunk_id y estados.
# Solo adopta UUID existentes si son preguntas manuales del mismo curso sin documento
# ni fragmento. Crea los UUID nuevos como preguntas activas con chunk_id=None
# y un estado inicial de repaso.
# @param session Sesión del lote; el llamador confirma o revierte todos los cambios.
# @param document Documento destino que delimita preguntas y curso de importación.
# @param settings Configuración de rutas y validación MCQ.
# @param blocks Bloques con IDs únicos y canónicos, o None para leer el archivo;
# aquí se revalidan solo los payloads.
# @return Contadores updated, imported y suspended; updated cuenta cambios de payload,
# no simples asociaciones.
# @exception ProjectionValidationError Si falla la lectura, la validación MCQ o la pertenencia de un UUID.
# @exception KeyError Si un bloque suministrado directamente carece de id.
# @exception SQLAlchemyError Si falla una consulta, borrado vectorial, alta o flush.
# @note Hace flush sin commit ni proyección. Un conflicto puede surgir después de otras
# modificaciones: ante un error, el llamador debe revertir el lote. Editar el texto
# conserva question_states y no reactiva preguntas suspendidas.
def sync_document_questions(session: Session, document: Document, settings: Settings,
                            blocks: list[dict] | None = None) -> dict:
    """Aplica una sync ya validada sin commit: el llamador confirma el lote completo."""
    if blocks is None:
        blocks = read_document_questions(document, settings)
    stats = {"updated": 0, "imported": 0, "suspended": 0}
    if blocks is None:
        return stats
    # Validamos todos los payloads antes de modificar las preguntas.
    blocks = [{**block, **_validated_payload(block, settings)} for block in blocks]
    by_id = {block["id"]: block for block in blocks}
    db_questions = document_questions(session, document)
    for question in db_questions:
        block = by_id.pop(question.id, None)
        if block is None:
            if question.status == "active":
                # Suspendemos con source_suspended=False para impedir la restauración por ingesta.
                question.status = "suspended"  # Conservamos la pregunta.
                question.source_suspended = False
                stats["suspended"] += 1
            continue
        # Actualizamos el contenido del UUID asociado sin adoptar la procedencia del archivo.
        _update_payload(session, question, block, stats)
        question.source_document_id = document.id
    for block in by_id.values():
        existing = session.get(Question, block["id"])
        if existing is not None:
            # Comprobamos que el UUID sea manual, del mismo curso y sin asociaciones.
            if (existing.course_id != document.course_id or existing.source_document_id is not None
                    or existing.chunk_id is not None):
                raise ProjectionValidationError(f"UUID ya pertenece a otro documento: {existing.id}")
            existing.source_document_id = document.id
            _update_payload(session, existing, block, stats)
            continue
        create_reviewable_question(
            session, id=block["id"],  # Conservamos el UUID del archivo.
            course_id=document.course_id, source_document_id=document.id,
            chunk_id=None,  # Importamos como pregunta manual.
            type=block.get("type", "mcq"), payload=_payload(block), status="active",
        )
        stats["imported"] += 1
    # Enviamos los cambios a la transacción del llamador con flush.
    session.flush()
    return stats


## @brief Extrae el contenido editable de un bloque validado.
# @details Recorta statement, answer y explanation; usa cadena vacía si falta explanation.
# Copia distractors sin modificar sus elementos.
# @param block Bloque validado con campos textuales y distractors iterable.
# @return Diccionario de contenido con lista nueva de distractores, sin identidad, tipo ni procedencia.
# @exception KeyError Si faltan statement, answer o distractors.
# @exception AttributeError Si un campo textual no admite strip.
# @exception TypeError Si distractors no es iterable.
def _payload(block: dict) -> dict:
    return {"statement": block["statement"].strip(), "answer": block["answer"].strip(),
            "distractors": list(block["distractors"]), "explanation": block.get("explanation", "").strip()}


## @brief Valida una pregunta MCQ y traduce sus errores a errores de proyección.
# @details Usa mcq si falta type. validate_mcq exige statement y answer no vacíos,
# explanation textual y al menos distractors_shown distractores no vacíos,
# únicos y distintos de answer tras normalizar.
# @param block Mapa de pregunta con contenido y type opcional.
# @param settings Límites que deben cumplir 1 <= distractors_shown <= distractors_stored.
# @return Payload con textos recortados y hasta distractors_stored distractores, sin id ni type.
# @exception ProjectionValidationError Si el tipo no es mcq o validate_mcq rechaza el contenido.
# @note Encadena MCQValidationError como causa de ProjectionValidationError.
def _validated_payload(block: dict, settings: Settings) -> dict:
    if block.get("type", "mcq") != "mcq":
        raise ProjectionValidationError("solo se admite el tipo mcq en la sincronización actual")
    try:
        return validate_mcq(block, settings)
    except MCQValidationError as exc:
        raise ProjectionValidationError(str(exc)) from exc


## @brief Actualiza el contenido modificado e invalida su vector.
# @details Compara new_payload con el actual. Si difieren, sustituye el contenido,
# borra vec_questions por question.id, limpia embedded_at e incrementa stats["updated"].
# Si coinciden, conserva el vector y el contador.
# @param session Sesión donde se borra el vector de la pregunta editada.
# @param question Pregunta existente con ID y payload disponibles.
# @param block Bloque validado del que se extrae el contenido editable.
# @param stats Acumulador con contador entero updated, que aumenta por cambio efectivo.
# @exception SQLAlchemyError Si falla la eliminación del vector o un autoflush asociado.
# @exception KeyError Si faltan campos requeridos del bloque o el contador updated.
# @note Conserva tipo, procedencia, status, source_suspended y question_states.
# Deja el commit al llamador, que debe revertir la transacción si falla el SQL tras asignar el payload.
def _update_payload(session: Session, question: Question, block: dict, stats: dict) -> None:
    new_payload = _payload(block)
    if new_payload != question.payload:
        question.payload = new_payload
        # Retiramos el vector anterior para recalcularlo con el texto nuevo.
        session.execute(text("DELETE FROM vec_questions WHERE question_id=:id"), {"id": question.id})
        question.embedded_at = None
        stats["updated"] += 1
