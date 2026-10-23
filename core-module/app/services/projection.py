## @file projection.py
# @brief Proyecta preguntas a Markdown editable y aplica su sincronización inversa manual.
# @details La base de datos aporta el estado que se exporta; el material Markdown
# de entrada sigue siendo la fuente de verdad del contenido de origen. La proyección
# contiene un frontmatter YAML editable y un cuerpo legible derivado: únicamente
# el frontmatter se importa al sincronizar. Los UUID conservan identidad y editar
# texto no reinicia estados de repaso; las ausencias suspenden preguntas sin borrarlas.
# @note SQLite y los archivos no comparten transacción. projection_dirty se confirma
# antes de publicar; el reemplazo atómico se reintenta tras fallos y el rollback
# descarta las intenciones en memoria que todavía no llegaron a un commit.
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

## @brief Ruta relativa convencional output/questions para las proyecciones editables de un curso.
# @details Es un Path de módulo; los constructores de rutas de este archivo
# expresan actualmente ese prefijo de forma literal y no consultan la constante.
QUESTIONS_SUBDIR = Path("output") / "questions"
## @brief Registrador del módulo que informa fallos de publicación sin perder la intención persistente de
# reparación.
# @details repair_projections emite avisos para errores recuperables y el callback
# posterior al commit registra excepciones cuando no logra ejecutar la reparación.
logger = logging.getLogger(__name__)


## @brief Señala que una proyección no puede aceptarse como entrada de sincronización.
# @details Especializa ValueError para comunicar frontmatter ilegible o ambiguo,
# identidad o payload inválidos, proyección pendiente y conflictos de pertenencia
# de UUID. Su mensaje explica la causa concreta; los fallos de lectura y de
# validación MCQ pueden conservar la excepción original como causa encadenada.
# @note No añade campos ni lógica propia de recuperación o rollback.
class ProjectionValidationError(ValueError):
    pass


## @brief Carga YAML seguro rechazando mapas con claves duplicadas o no hashables.
# @details Conserva las restricciones de yaml.SafeLoader y redefine la construcción
# de mapas para comprobar unicidad después de expandir fusiones YAML. Así evita
# que una segunda clave o una fusión sobrescriban silenciosamente datos del
# frontmatter que deben validarse como una única representación.
# @note Se usa solo para importar el frontmatter; el cuerpo Markdown no se analiza como YAML.
class _UniqueKeyLoader(yaml.SafeLoader):
    ## @brief Construye un mapa YAML únicamente si todas sus claves son válidas y únicas.
    # @details Expande las fusiones con flatten_mapping, construye cada clave con
    # la política deep y registra su valor en seen. La comparación se hace sobre
    # los objetos construidos: una repetición se rechaza antes de delegar la creación
    # definitiva del diccionario en SafeLoader. Los TypeError de pertenencia o alta
    # en el conjunto se traducen a ProjectionValidationError por clave inválida.
    # @param self Instancia actual del modelo o servicio que ejecuta el método.
    # @param node Nodo YAML de mapeo cuyas parejas clave-valor se desean construir.
    # @param deep Indicador que se transmite a la construcción de objetos y al método heredado; por defecto
    # False.
    # @return Diccionario construido por SafeLoader tras comprobar sus claves.
    # @exception ProjectionValidationError Si una clave se repite tras expandir fusiones o no admite hash.
    # @exception YAMLError Si la expansión o la construcción heredada encuentra nodos YAML inválidos.
    # @note flatten_mapping puede transformar node; no hay cambios en disco ni en la base de datos.
    def construct_mapping(self, node, deep=False):
        # Tras resolver fusiones YAML se rechazan claves repetidas o no utilizables en un conjunto.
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


## @brief Resuelve la ruta actual de proyección dentro del curso y del directorio del documento.
# @details Toma el stem de document.relative_path y forma
# output/questions/<id>/<stem>-questions.md mediante course_path. El directorio
# con ID separa documentos con igual nombre base; el confinamiento lo comprueba
# el servicio de rutas, incluida la prohibición de enlaces simbólicos internos.
# @param document Documento persistido con ID, ruta relativa y relación course disponibles.
# @param settings Configuración de DATA_DIR usada para resolver la ruta del curso.
# @return Path absoluto validado del archivo de proyección, exista o no.
# @exception UnsafePathError Si el slug o la ruta construida incumplen las reglas del almacén.
# @note No crea directorios, escribe archivos ni comprueba que la proyección esté actualizada.
def projection_path(document: Document, settings: Settings) -> Path:
    # El directorio con ID separa documentos que comparten el mismo nombre base.
    stem = Path(document.relative_path).stem
    return course_path(settings, document.course.slug,
                       f"output/questions/{document.id}/{stem}-questions.md")


## @brief Resuelve la ubicación antigua de una proyección sin subdirectorio por ID.
# @details Forma output/questions/<stem>-questions.md dentro del curso. Esta
# ubicación puede ser compartida por documentos homónimos, por lo que su lectura
# requiere comprobar después el campo document del frontmatter. Se consulta
# exclusivamente como alternativa cuando falta el archivo en la ruta actual.
# @param document Documento cuya ruta de origen determina el nombre base y cuyo curso delimita el destino.
# @param settings Configuración del almacén para validar y resolver la ubicación antigua.
# @return Path absoluto validado de la proyección heredada, sin comprobar su existencia.
# @exception UnsafePathError Si el curso o la ruta construida no cumplen las restricciones de rutas.
# @note No migra ni elimina el archivo antiguo y no crea una proyección nueva.
def _legacy_path(document: Document, settings: Settings) -> Path:
    return course_path(settings, document.course.slug, f"output/questions/{Path(document.relative_path).stem}-questions.md")


## @brief Recupera todas las preguntas asociadas al documento, también por procedencia histórica.
# @details Selecciona con una condición OR la asociación source_document_id o
# un chunk_id perteneciente a cualquier fragmento del documento, incluidos los
# retirados. No filtra por estado de pregunta ni por deleted_at. Ordena por
# created_at e id para obtener un orden estable en proyección y reconciliación.
# @param session Sesión que ejecuta la consulta y mantiene las entidades devueltas.
# @param document Documento persistido cuyo ID delimita asociaciones directas y fragmentos.
# @return Lista de Question en orden de creación e ID, sin repetir una fila por cumplir ambas asociaciones.
# @exception SQLAlchemyError Si falla la consulta o un autoflush previo.
# @note No confirma la transacción ni modifica explícitamente estados o relaciones.
def document_questions(session: Session, document: Document) -> list[Question]:
    # Incluye asociación directa y procedencia por fragmento, incluso retirado; ordena por creación e ID.
    return list(session.scalars(select(Question).where(or_(
        Question.source_document_id == document.id,
        Question.chunk_id.in_(select(DocumentChunk.id).where(DocumentChunk.document_id == document.id)),
    )).order_by(Question.created_at, Question.id)))


## @brief Representa una pregunta como bloque serializable del frontmatter.
# @details Expone id, type y chunk_id junto con statement, answer, distractors
# y explanation del payload. Los textos ausentes se representan con cadena
# vacía y distractors con lista vacía. La procedencia exportada es informativa:
# la sincronización no adopta chunk_id para preguntas existentes o importadas.
# @param question Pregunta con identidad, tipo, procedencia y payload de diccionario disponibles.
# @return Diccionario de exportación; la lista de distractores existente se referencia sin copiarla.
# @note No valida la pregunta, no altera su payload y no serializa su estado de repaso.
def _question_block(question: Question) -> dict:
    # UUID y chunk_id acompañan al contenido exportado para conservar su identidad y procedencia visibles.
    return {
        "id": question.id,
        "type": question.type,
        "chunk_id": question.chunk_id,
        "statement": question.payload.get("statement", ""),
        "answer": question.payload.get("answer", ""),
        "distractors": question.payload.get("distractors", []),
        "explanation": question.payload.get("explanation", ""),
    }


## @brief Genera el Markdown completo de una proyección a partir de las preguntas activas.
# @details Filtra document_questions por status active y conserva su orden.
# frontmatter contiene la ruta document y los bloques questions, que safe_dump
# serializa permitiendo Unicode. body_lines construye la vista legible de
# enunciado, respuesta, distractores y explicación opcional. Ambos representan
# la misma selección, pero solo el frontmatter será entrada de sincronización.
# @param session Sesión que consulta las preguntas asociadas al documento.
# @param document Documento cuya ruta identifica la proyección y encabeza el cuerpo legible.
# @return Cadena con delimitadores YAML iniciales, frontmatter y cuerpo Markdown, incluso sin preguntas
# activas.
# @exception SQLAlchemyError Si falla la consulta de preguntas o un autoflush asociado.
# @exception YAMLError Si la representación del frontmatter no puede serializarse con SafeDumper.
# @note No escribe archivos, no confirma cambios y no incorpora estados de repaso al contenido editable.
def _render(session: Session, document: Document) -> str:
    # Solo las preguntas activas alimentan tanto la lista YAML como el cuerpo legible.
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


## @brief Publica contenido UTF-8 mediante un temporal y un reemplazo atómico del destino.
# @details Crea el directorio padre y un NamedTemporaryFile en ese mismo
# directorio. temporary guarda su ruta para limpiar restos en finally; el
# contenido se escribe, vacía y sincroniza con fsync antes de os.replace.
# Situar ambos archivos juntos permite el reemplazo dentro del mismo sistema
# de archivos. No se sincroniza explícitamente el directorio tras el rename.
# @param path Ruta validada del archivo de destino que se creará o sustituirá.
# @param content Contenido completo que se codificará como UTF-8 en el temporal.
# @return None una vez reemplazado el destino y ejecutada la limpieza del temporal.
# @exception OSError Si fallan directorios, temporal, escritura, fsync, reemplazo o limpieza.
# @exception UnicodeEncodeError Si content no puede representarse en UTF-8.
# @note Puede crear directorios y sustituir un archivo existente; no modifica SQLite.
# Si la limpieza falla después del reemplazo, el destino puede estar ya publicado aunque se propague un error.
def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # El temporal se crea en el directorio de destino y se sincroniza antes de reemplazar el archivo.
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


## @brief Reintenta publicar documentos marcados como pendientes usando sesiones independientes.
# @details Obtiene una instantánea de IDs con projection_dirty y aplica el
# filtro opcional document_ids. Para cada candidato abre otra sesión, ejecuta
# BEGIN IMMEDIATE y vuelve a comprobar su existencia y marca bajo el bloqueo
# de escritura. Renderiza y reemplaza el archivo antes de limpiar dirty y
# projection_error. Los OSError y ValueError de esa publicación se registran
# como fallo, mantienen dirty y guardan el error; cada documento procesado se
# confirma por separado, incluido el registro de un fallo recuperable.
# @param bind Engine o Connection de SQLAlchemy al que se vinculan las sesiones nuevas.
# @param settings Configuración de las rutas de proyección de los documentos seleccionados.
# @param document_ids IDs admitidos por el filtro, None para todos los pendientes o lista vacía para ninguno.
# @return Contadores projected y failed de los intentos realizados; candidatos desaparecidos o ya limpios no
# cuentan.
# @exception SQLAlchemyError Si falla la selección, el bloqueo, la carga o el commit; no se contabiliza como
# fallo de archivo.
# @exception YAMLError Si el renderizado produce un error YAML que no es OSError ni ValueError.
# @note Confirma cada resultado en una transacción propia. Un fallo de commit tras
# os.replace puede dejar el archivo actualizado y dirty aún persistente; reintentar
# vuelve a publicar desde SQLite. Las sesiones de origen pueden conservar atributos obsoletos.
def repair_projections(bind, settings: Settings, document_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    # La marca persistente selecciona reparaciones pendientes; la lista opcional limita cuáles se procesan.
    with Session(bind=bind) as session:
        ids = list(session.scalars(select(Document.id).where(Document.projection_dirty.is_(True))))
    for document_id in ids:
        if document_ids is not None and document_id not in document_ids:
            continue
        with Session(bind=bind) as session:
            # Serializa el snapshot/export con las escrituras SQLite concurrentes.
            session.execute(text("BEGIN IMMEDIATE"))
            document = session.get(Document, document_id)
            # Se vuelve a comprobar dirty bajo la transacción de escritura antes de renderizar.
            if document is None or not document.projection_dirty:
                continue
            try:
                _atomic_write(projection_path(document, settings), _render(session, document))
            except (OSError, ValueError) as exc:
                # Estos fallos conservan dirty y guardan el error para que pueda reintentarse la publicación.
                document.projection_error = str(exc)
                stats["failed"] += 1
                logger.warning("Proyección pendiente para documento %s: %s", document_id, exc)
            else:
                # dirty solo se limpia si la escritura terminó; su limpieza se confirma después en SQLite.
                document.projection_dirty = False
                document.projection_error = None
                stats["projected"] += 1
            session.commit()
    return stats


## @brief Atiende el commit exterior publicando las proyecciones solicitadas por la sesión.
# @details Si todavía hay una transacción anidada, conserva las intenciones.
# Al llegar al commit exterior extrae question_projections de session.info y
# llama a repair_projections con sesiones nuevas, un documento y su configuración
# por vez. Cada excepción de reparación se captura y registra porque el commit
# de origen ya ocurrió; la marca persistente permite retomar el trabajo después.
# @param session Sesión que emitió el evento after_commit y contiene las intenciones pendientes.
# @return None; las intenciones consumidas se intentan publicar o quedan reparables mediante dirty.
# @note Callback de SQLAlchemy: no revierte el commit original ni propaga las
# excepciones ordinarias de cada reparación; esta puede efectuar commits independientes.
def _after_commit(session: Session) -> None:
    # Un commit anidado no publica; las intenciones se consumen al llegar al commit exterior.
    if session.in_nested_transaction():
        return
    pending = session.info.pop("question_projections", {})
    for document_id, settings in pending.items():
        try:
            # La reparación abre sesiones nuevas para leer el estado que ya se confirmó.
            repair_projections(session.get_bind(), settings, [document_id])
        except Exception:
            # El commit ya ocurrió. La marca dirty permite reparar tras reiniciar.
            logger.exception("No se pudo publicar la proyección del documento %s", document_id)


## @brief Descarta las intenciones en memoria cuando la sesión emite un rollback.
# @details Retira question_projections de session.info si existe. No distingue
# aquí un rollback exterior de uno anidado, no desregistra los listeners y no
# intenta publicar; las consecuencias persistentes del rollback corresponden
# a SQLAlchemy, no a una operación de este callback sobre archivos o marcas.
# @param session Sesión que emitió after_rollback y puede contener publicaciones programadas.
# @return None; la entrada de intenciones pendientes queda ausente de la sesión.
# @note No elimina archivos ni limpia marcas dirty que ya se hubieran confirmado en otra transacción.
def _after_rollback(session: Session) -> None:
    # El rollback descarta las intenciones de publicación que permanecían en memoria en esta sesión.
    session.info.pop("question_projections", None)


## @brief Registra en la transacción una intención de proyección reparable para el documento.
# @details Fija projection_dirty y fuerza su seguimiento con flag_modified.
# Guarda document.id y settings en question_projections; repetir la llamada
# sustituye la configuración de ese documento. question_projection_events
# evita registrar más de una vez los callbacks de commit y rollback por sesión.
# Calcula la ruta de destino al final, sin escribir todavía ningún archivo.
# @param session Sesión de la transacción que debe confirmar la intención antes de publicarla.
# @param document Documento persistido y asociado a la sesión cuya proyección queda pendiente.
# @param settings Configuración de rutas que se conserva para la reparación posterior al commit.
# @return Path validado donde se intentará publicar, sin garantizar que el archivo exista o ya esté
# actualizado.
# @exception UnsafePathError Si no puede construirse una ruta confinada al curso; la intención ya pudo
# registrarse.
# @exception InvalidRequestError Si flag_modified no puede marcar el atributo del documento recibido.
# @note No hace commit. El rollback descarta las intenciones en memoria; el commit
# exterior permite la publicación en otra sesión. La instancia original puede seguir mostrando dirty=True tras
# repararse.
def project_document_questions(session: Session, document: Document, settings: Settings) -> Path:
    """Programa una proyección reparable; solo publica después del commit."""
    document.projection_dirty = True
    # La publicación usa otra sesión; la instancia original puede seguir en True.
    flag_modified(document, "projection_dirty")
    # Una intención por documento conserva su configuración; llamadas repetidas sustituyen esa entrada.
    session.info.setdefault("question_projections", {})[document.id] = settings
    if not session.info.get("question_projection_events"):
        # Los manejadores se registran una sola vez por sesión, aunque se programen varios documentos.
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_rollback", _after_rollback)
        session.info["question_projection_events"] = True
    return projection_path(document, settings)


## @brief Lee y valida exclusivamente el frontmatter de una proyección editable existente.
# @details Busca primero la ruta con ID y, solo si falta, la heredada. Si ambas
# faltan devuelve None antes de comprobar dirty; si hay archivo y dirty está
# activo, lo rechaza. Exige delimitadores YAML al principio y carga solo ese
# bloque con _UniqueKeyLoader. Valida document contra la ruta exacta de origen,
# questions como lista y cada elemento como mapa. Canoniza cada UUID antes de
# comprobar duplicados y combina el bloque con su payload MCQ validado. El cuerpo
# Markdown y sus cambios no intervienen; una lista vacía es una entrada válida.
# @param document Documento cuya identidad, ruta, curso y marca dirty determinan la lectura permitida.
# @param settings Configuración de rutas y de las reglas de validación de preguntas MCQ.
# @return Lista de bloques con UUID canónico y payload normalizado, o None si no existe proyección en ninguna
# ruta.
# @exception ProjectionValidationError Si la ruta actual es inválida, hay proyección pendiente,
# falta el frontmatter, no se puede leer o interpretar, hay claves repetidas,
# identidad ajena, estructura incorrecta, UUID inválido o repetido, o payload MCQ no válido.
# @exception UnsafePathError Si la ruta heredada de respaldo es inválida; su cálculo queda fuera de la
# traducción inicial de errores.
# @exception OSError Si una comprobación de existencia propaga un fallo del sistema de archivos fuera del
# bloque de lectura.
# @note No importa preguntas, no modifica estados ni hace commit; las claves
# adicionales del bloque, como chunk_id, se conservan para el consumidor sin otorgarles autoridad sobre la
# procedencia.
def read_document_questions(document: Document, settings: Settings) -> list[dict] | None:
    try:
        path = projection_path(document, settings)
    except ValueError as exc:
        raise ProjectionValidationError(str(exc)) from exc
    if not path.exists():
        # La ruta antigua solo se consulta cuando falta el archivo en el directorio con ID.
        path = _legacy_path(document, settings)
    if not path.exists():
        return None
    if document.projection_dirty:
        # Una proyección marcada como pendiente no se acepta como entrada de sincronización.
        raise ProjectionValidationError("proyección pendiente: repárala antes de sincronizar")
    try:
        content = path.read_text(encoding="utf-8")
        # Solo se interpreta el frontmatter inicial; las ediciones del cuerpo legible no se importan.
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
        # Se comprueba la unicidad tras convertir cada UUID a su representación canónica.
        if question_id in seen:
            raise ProjectionValidationError(f"UUID duplicado: {question_id}")
        seen.add(question_id)
        blocks.append({**block, **_validated_payload(block, settings), "id": question_id})
    return blocks


## @brief Aplica una sincronización manual de preguntas dentro de la transacción del llamador.
# @details Con blocks=None lee la proyección; la ausencia de archivo devuelve
# contadores a cero, mientras que una lista vacía suspende las preguntas activas
# asociadas. Valida todos los payloads antes de modificar preguntas. by_id consume
# las coincidencias: actualiza su texto y asociación directa, pero conserva tipo,
# chunk_id, estado de pregunta y estado de repaso existentes. Las preguntas activas
# ausentes pasan a suspended con source_suspended=False para evitar que la ingesta
# las restaure. Un UUID restante solo puede adoptar una pregunta manual del mismo
# curso sin documento ni fragmento asociados; los demás conflictos se rechazan.
# Los UUID nuevos se crean activos, con chunk_id=None y estado de repaso inicial.
# @param session Sesión del lote; el llamador debe confirmar o revertir todos los cambios.
# @param document Documento destino que delimita preguntas asociadas y curso de las importaciones.
# @param settings Configuración de rutas y validación MCQ usada antes de aplicar los cambios.
# @param blocks Bloques ya leídos con IDs únicos y canónicos, o None para leer el archivo; aquí solo se
# revalidan los payloads.
# @return Contadores updated, imported y suspended; updated cuenta cambios efectivos de payload, no simples
# asociaciones.
# @exception ProjectionValidationError Si falla la lectura o validación MCQ, o un UUID restante pertenece a
# otro origen.
# @exception KeyError Si los bloques suministrados directamente carecen del id exigido por el contrato previo
# de lectura.
# @exception SQLAlchemyError Si fallan consultas, borrados vectoriales, altas de preguntas o flush.
# @note Solo hace flush, sin commit ni programación de proyección. Un conflicto
# de pertenencia puede aparecer después de otras modificaciones: el llamador debe
# hacer rollback del lote ante error. Editar texto no reinicia question_states ni reactiva preguntas
# suspendidas.
def sync_document_questions(session: Session, document: Document, settings: Settings,
                            blocks: list[dict] | None = None) -> dict:
    """Aplica una sync ya validada sin commit: el llamador confirma el lote completo."""
    if blocks is None:
        blocks = read_document_questions(document, settings)
    stats = {"updated": 0, "imported": 0, "suspended": 0}
    if blocks is None:
        return stats
    # Los payloads se validan antes de modificar preguntas; el llamador conserva la responsabilidad del commit.
    blocks = [{**block, **_validated_payload(block, settings)} for block in blocks]
    by_id = {block["id"]: block for block in blocks}
    db_questions = document_questions(session, document)
    for question in db_questions:
        block = by_id.pop(question.id, None)
        if block is None:
            if question.status == "active":
                # La ausencia en el archivo no es suspensión por origen, por lo que la ingesta no la restaura.
                question.status = "suspended"  # nunca borrar
                question.source_suspended = False
                stats["suspended"] += 1
            continue
        # Para UUID ya asociados se actualiza el payload sin adoptar el chunk_id ni el estado del archivo.
        _update_payload(session, question, block, stats)
        question.source_document_id = document.id
    for block in by_id.values():
        existing = session.get(Question, block["id"])
        if existing is not None:
            # Compatibilidad con preguntas manuales antiguas sin asociación.
            if (existing.course_id != document.course_id or existing.source_document_id is not None
                    or existing.chunk_id is not None):
                raise ProjectionValidationError(f"UUID ya pertenece a otro documento: {existing.id}")
            existing.source_document_id = document.id
            _update_payload(session, existing, block, stats)
            continue
        create_reviewable_question(
            session, id=block["id"],  # conserva el UUID del archivo
            course_id=document.course_id, source_document_id=document.id,
            chunk_id=None,  # pregunta creada manualmente
            type=block.get("type", "mcq"), payload=_payload(block), status="active",
        )
        stats["imported"] += 1
    # flush envía los cambios a la transacción actual sin confirmarla ni programar una proyección.
    session.flush()
    return stats


## @brief Extrae una copia del contenido editable de un bloque de pregunta ya validado.
# @details Selecciona únicamente statement, answer, distractors y explanation.
# Recorta los extremos de los textos y copia la lista de distractores sin alterar
# sus elementos. explanation ausente se trata como cadena vacía. La identidad,
# el tipo y la procedencia no forman parte del payload devuelto.
# @param block Bloque validado con statement y answer de texto, distractors iterable y explanation textual
# opcional.
# @return Diccionario de contenido con una lista nueva de distractores y sin campos de identidad o estado.
# @exception KeyError Si faltan statement, answer o distractors al incumplir el contrato de entrada validada.
# @exception AttributeError Si un campo textual no admite strip por no haberse validado previamente.
# @exception TypeError Si distractors no es iterable al construir su copia.
# @note No valida reglas MCQ, no modifica el bloque y no toca estados de repaso.
def _payload(block: dict) -> dict:
    return {"statement": block["statement"].strip(), "answer": block["answer"].strip(),
            "distractors": list(block["distractors"]), "explanation": block.get("explanation", "").strip()}


## @brief Exige tipo MCQ y adapta su validación al contrato de errores de proyección.
# @details Interpreta type ausente como mcq y rechaza cualquier otro valor.
# validate_mcq exige enunciado y respuesta no vacíos, distractores suficientes,
# distintos y ajenos a la respuesta, explicación textual y una configuración
# coherente. Devuelve textos recortados y limita distractores a distractors_stored;
# los MCQValidationError se encadenan como ProjectionValidationError.
# @param block Mapa de pregunta a validar, con campos de contenido y type opcional.
# @param settings Configuración de cantidad de distractores mostrados y almacenados.
# @return Diccionario normalizado de statement, answer, distractors y explanation, sin id ni type.
# @exception ProjectionValidationError Si el tipo no es mcq o incumple alguna regla de validate_mcq.
# @note No modifica el bloque original ni escribe en disco o en la base de datos.
def _validated_payload(block: dict, settings: Settings) -> dict:
    if block.get("type", "mcq") != "mcq":
        raise ProjectionValidationError("solo se admite el tipo mcq en la sincronización actual")
    try:
        return validate_mcq(block, settings)
    except MCQValidationError as exc:
        raise ProjectionValidationError(str(exc)) from exc


## @brief Sustituye contenido modificado e invalida su vector sin alterar la planificación de repaso.
# @details Construye new_payload a partir de un bloque validado y lo compara
# con el payload actual. Solo si difieren asigna el nuevo contenido, elimina
# vec_questions por question.id, limpia embedded_at e incrementa stats[updated].
# Si son iguales conserva tanto el vector como el contador. No modifica tipo,
# procedencia, status, source_suspended ni la entidad question_states.
# @param session Sesión de la transacción donde se borra el vector de la pregunta editada.
# @param question Pregunta existente que recibirá el contenido, con ID y payload disponibles.
# @param block Bloque previamente validado del que se extrae el nuevo contenido editable.
# @param stats Diccionario mutable con contador entero updated, que aumenta solo por cambio efectivo.
# @return None; aplica modificaciones en memoria y SQL a la transacción actual cuando hay diferencias.
# @exception SQLAlchemyError Si falla la eliminación del vector o un autoflush asociado.
# @exception KeyError Si faltan campos requeridos del bloque o el contador updated del acumulador.
# @note No hace commit ni reinicia estados o historial de repaso. Si falla el SQL
# después de asignar el payload, el llamador debe revertir la transacción completa.
def _update_payload(session: Session, question: Question, block: dict, stats: dict) -> None:
    new_payload = _payload(block)
    # Editar texto jamás toca question_states (decisión 15).
    if new_payload != question.payload:
        question.payload = new_payload
        # El texto cambiado pierde su vector y la marca de vectorización para permitir su recálculo.
        session.execute(text("DELETE FROM vec_questions WHERE question_id=:id"), {"id": question.id})
        question.embedded_at = None
        stats["updated"] += 1
