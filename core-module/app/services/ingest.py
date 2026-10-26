## @file ingest.py
# @brief Indexa Markdown y reconcilia documentos, fragmentos y preguntas de origen.
# @details Usa el Markdown como fuente y la base de datos como índice derivado.
# Conserva las ocurrencias de cada hash y el historial de los fragmentos retirados.
# Vectoriza automáticamente; la generación de preguntas requiere confirmación manual.
# @note La ingesta y el encolado hacen commit. El reescaneo puede confirmar cambios
# parciales; las proyecciones se publican después del commit.
"""Ingestión de Markdown (decisiones 2, 8, 9, 10).

- Markdown = fuente de verdad; la BD es índice derivado.
- Subida por API ingiere de inmediato; archivos copiados a mano solo se
  detectan con POST /admin/rescan (sin watcher ni escaneo al arrancar).
- Detección de cambios por hash de fragmento (SHA-256; opción normalizada):
  hashes desaparecidos → sus preguntas se suspenden (reversible);
  hashes nuevos → fragmentos listos para (re)generar, solo tras confirmación
  manual (endpoint de generación por lote).
- Indexación (trocear/vectorizar) automática e idempotente; generación manual.
"""

import hashlib
import re
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass

from markdown_it import MarkdownIt
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import Settings
from ..db import begin_write
from ..models import (
    CHUNKER_VERSION,
    MATERIAL_SUBDIRS,
    Course,
    Document,
    DocumentChunk,
    Job,
    Question,
    utcnow,
)
from .dedup import insert_chunk_vector, mark_embedded
from .embeddings import EmbeddingClient
from .projection import document_questions, project_document_questions
from .paths import course_path, data_path, validate_relative, validate_slug

## @brief Localiza encabezados y bloques con un parser Markdown compartido.
# @details Sus mapas usan índices de líneas físicas; las matemáticas se detectan aparte.
_md = MarkdownIt()


## @brief Normaliza el texto para comparar el contenido de los fragmentos.
# @details Aplica NFKD y minúsculas, conserva los caracteres admitidos por \w y \s
# y compacta los espacios. La puntuación y las marcas combinantes excluidas se pierden.
# @param text Texto original del fragmento.
# @return Texto normalizado y recortado, posiblemente vacío.
def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).lower()
    text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


## @brief Calcula el SHA-256 del contenido de un fragmento.
# @details Aplica normalize_text si settings.hash_normalized está activo y codifica
# en UTF-8. La ruta y el ordinal quedan fuera del hash: varias ocurrencias pueden compartirlo.
# @param text Contenido completo del fragmento.
# @param settings Configuración que elige texto normalizado o literal.
# @return Hash hexadecimal de 64 caracteres.
# @exception UnicodeEncodeError Si el texto contiene sustitutos inválidos para UTF-8.
# @note El hash del documento completo siempre usa el Markdown literal.
def content_hash(text: str, settings: Settings) -> str:
    if settings.hash_normalized:
        text = normalize_text(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


## @brief Estima los tokens del texto a razón de cuatro caracteres por token.
# @param text Texto que se mide, incluida la cadena vacía.
# @return max(1, len(text) // 4), con división entera.
# @note Orienta el empaquetado; el tokenizador del modelo puede dar otra cuenta.
def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


## @brief Agrupa el contenido de una sección con su ruta de encabezados.
# @details El constructor generado asigna ambos campos sin validarlos.
# Dos secciones con los mismos valores pueden representar ocurrencias distintas.
# @param heading_path Ruta asignada al construir la sección.
# @param content Contenido asignado al construir la sección.
@dataclass
class Section:
    ## @brief Conserva los títulos unidos por « > »; la cadena vacía identifica el preámbulo.
    # @note Restringe las fusiones de secciones y no participa en content_hash.
    heading_path: str
    ## @brief Conserva el Markdown fuente que se indexará, con finales normalizados al trocear.
    # @note Si la sección carece de cuerpo, puede contener su encabezado fuente.
    content: str


## @brief Divide Markdown en secciones conservando la jerarquía de sus encabezados.
# @details Abre sección con heading_open de nivel cero, con mapa y fuera de las
# matemáticas. Conserva los encabezados sin cuerpo al abrir un hermano o ancestro
# y al terminar; los ancestros vacíos intermedios aportan su título a la ruta.
# @param markdown Documento Markdown completo.
# @return Secciones en orden, con rutas unidas por « > » y cuerpos sin LF en los extremos.
# El preámbulo tiene ruta vacía; los cuerpos de solo espacios se omiten.
# @note _source_lines normaliza CRLF y CR a LF y conserva el resto del texto fuente.
def split_sections(markdown: str) -> list[Section]:
    """Trocea por encabezados manteniendo la ruta (ej. 'Grafos > Recorridos > BFS')."""
    tokens = _md.parse(markdown)
    sections: list[Section] = []
    # Conservamos niveles y títulos en heading_stack para formar la ruta.
    heading_stack: list[tuple[int, str]] = []
    lines = _source_lines(markdown)
    math_ranges = _display_math_ranges(lines, tokens)
    # Medimos cursor y los mapas en líneas: inicio incluido y fin excluido.
    cursor = 0
    pending_heading = ""
    for i, token in enumerate(tokens):
        # Comprobamos que el encabezado abra sección fuera de las matemáticas.
        if token.type != "heading_open" or token.level != 0 or token.map is None:
            continue
        start, end = token.map
        if any(begin <= start < finish for begin, finish in math_ranges):
            continue
        level = int(token.tag[1])
        body = "".join(lines[cursor:start]).strip("\n")
        path = " > ".join(title for _, title in heading_stack)
        if body.strip():
            sections.append(Section(path, body))
        elif heading_stack and level <= heading_stack[-1][0]:
            # Conservamos el encabezado sin cuerpo al abrir un hermano o ancestro.
            sections.append(Section(path, pending_heading))
        title = tokens[i + 1].content.strip()
        # Retiramos de la pila los títulos de nivel igual o mayor al nuevo.
        heading_stack = [(depth, value) for depth, value in heading_stack if depth < level]
        heading_stack.append((level, title))
        pending_heading = "".join(lines[start:end]).strip("\n")
        cursor = end
    body = "".join(lines[cursor:]).strip("\n")
    path = " > ".join(title for _, title in heading_stack)
    if body.strip():
        sections.append(Section(path, body))
    elif heading_stack:
        sections.append(Section(path, pending_heading))
    return sections


## @brief Normaliza los finales a LF y separa las líneas físicas del Markdown.
# @details Divide solo por LF para conservar los índices del parser; los separadores
# Unicode permanecen dentro de la línea.
# @param value Texto fuente cuyos finales se normalizan.
# @return Lista no vacía cuya unión reproduce el texto con finales LF.
# La última línea puede estar vacía y no recibe un LF añadido.
def _source_lines(value: str) -> list[str]:
    parts = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [line + "\n" for line in parts[:-1]] + [parts[-1]]


## @brief Localiza bloques matemáticos multilínea para evitar cortes internos.
# @details Fuera de fence y code_block, abre un rango si la línea empieza por $$
# y lo contiene una sola vez, o por \[ sin terminar en \]. Una línea posterior
# que termina en el cierre completa el rango; si falta, lo extiende hasta el final.
# Las fórmulas cerradas en una sola línea no abren rangos.
# @param lines Líneas físicas normalizadas, alineadas con los mapas del parser.
# @param tokens Tokens del mismo Markdown, con los mapas de los bloques de código.
# @return Pares (inicio incluido, fin excluido) ordenados y medidos en líneas.
def _display_math_ranges(lines: list[str], tokens) -> list[tuple[int, int]]:
    # Excluimos los bloques de código de la búsqueda de delimitadores matemáticos.
    code = [token.map for token in tokens if token.type in ("fence", "code_block") and token.map]
    ranges = []
    opening = None
    closing = ""
    for index, line in enumerate(lines):
        if any(start <= index < end for start, end in code):
            continue
        stripped = line.strip()
        if opening is not None:
            if stripped.endswith(closing):
                ranges.append((opening, index + 1))
                opening = None
        elif stripped.startswith("$$") and stripped.count("$$") == 1:
            opening, closing = index, "$$"
        elif stripped.startswith("\\[") and not stripped.endswith("\\]"):
            opening, closing = index, "\\]"
    if opening is not None:
        # Protegemos hasta el final si falta el cierre de opening.
        ranges.append((opening, len(lines)))
    return ranges


## @brief Divide el Markdown en bloques que el empaquetado mantendrá completos.
# @details Corta en los inicios de tokens de nivel cero, salvo los interiores
# de rangos matemáticos. Los bloques del parser mantienen juntos código y listas.
# @param content Cuerpo de la sección que se divide.
# @return Bloques consecutivos cuya unión reproduce el contenido con finales LF.
# @note Un bloque indivisible puede superar chunk_max_tokens.
def _markdown_blocks(content: str) -> list[str]:
    lines = _source_lines(content)
    tokens = _md.parse(content)
    math_ranges = _display_math_ranges(lines, tokens)
    # Reunimos en boundaries los extremos y los inicios de bloques permitidos.
    boundaries = {0, len(lines)}
    for token in tokens:
        if token.level == 0 and token.map is not None:
            start = token.map[0]
            if not any(begin < start < end for begin, end in math_ranges):
                boundaries.add(start)
    ordered = sorted(boundaries)
    return ["".join(lines[start:end]) for start, end in zip(ordered, ordered[1:])]


## @brief Fusiona secciones pequeñas de la misma ruta y divide las grandes por bloques.
# @details Fusiona buffer con la siguiente sección si comparten padre y heading_path
# y buffer no alcanza chunk_min_tokens. Después divide las que superan chunk_max_tokens.
# @param sections Secciones ordenadas por aparición en el documento.
# @param settings Umbrales estimados chunk_min_tokens y chunk_max_tokens.
# @return Secciones empaquetadas en el mismo orden y con las mismas rutas;
# reutiliza las originales cuando no necesita reconstruirlas.
# @note Los bloques indivisibles pueden exceder el máximo y los residuos quedar bajo el mínimo.
def pack_sections(sections: list[Section], settings: Settings) -> list[Section]:
    """Fusiona secciones pequeñas con la siguiente del mismo padre; subdivide
    las grandes por párrafos. Cotas: CHUNK_MIN_TOKENS / CHUNK_MAX_TOKENS."""
    merged: list[Section] = []
    buffer: Section | None = None
    for section in sections:
        if buffer is None:
            buffer = section
            continue
        same_parent = buffer.heading_path.rsplit(" > ", 1)[0] == section.heading_path.rsplit(" > ", 1)[0]
        # Exigimos la misma ruta para conservar el contexto del buffer.
        if same_parent and buffer.heading_path == section.heading_path and estimate_tokens(buffer.content) < settings.chunk_min_tokens:
            buffer = Section(
                section.heading_path,
                f"{buffer.content}\n\n{section.content}",
            )
        else:
            merged.append(buffer)
            buffer = section
    if buffer is not None:
        merged.append(buffer)

    packed: list[Section] = []
    for section in merged:
        if estimate_tokens(section.content) <= settings.chunk_max_tokens:
            packed.append(section)
            continue
        paragraphs = _markdown_blocks(section.content)
        # Acumulamos bloques en current hasta que el siguiente supere chunk_max_tokens.
        current = ""
        for paragraph in paragraphs:
            candidate = current + paragraph
            if current and estimate_tokens(candidate) > settings.chunk_max_tokens:
                if current.strip():
                    packed.append(Section(section.heading_path, current.strip("\n")))
                current = paragraph
            else:
                current = candidate
        if current.strip():
            packed.append(Section(section.heading_path, current.strip("\n")))
    return packed


## @brief Trocea el Markdown por encabezados y empaqueta sus bloques según el tamaño.
# @details Combina split_sections y pack_sections para conservar las rutas y
# mantener completos el código y las matemáticas multilínea.
# @param markdown Markdown fuente que se indexará.
# @param settings Tamaños mínimo y máximo estimados de los fragmentos.
# @return Fragmentos Section en orden, listos para calcular hashes y reconciliar ocurrencias.
def chunk_markdown(markdown: str, settings: Settings) -> list[Section]:
    return pack_sections(split_sections(markdown), settings)


## @brief Vectoriza los fragmentos pendientes si el servicio responde.
# @details Solicita en una llamada los contenidos con embedded_at vacío.
# Si recibe None, conserva las marcas para reintentar; si recibe vectores, los inserta
# en vec_chunks antes de marcar los fragmentos. Procesa solo los pares que produce zip;
# la validación de cantidad y dimensión corresponde al cliente.
# @param session Sesión donde se insertan los vectores y se actualizan las marcas.
# @param chunks Fragmentos persistidos, con ID disponible para vec_chunks.
# @param settings Configuración de la interfaz; esta función no la consulta.
# @param embedder Cliente que devuelve vectores o None si no puede obtenerlos.
# @exception SQLAlchemyError Si falla la inserción en vec_chunks.
# @note Acumula los cambios en la transacción del llamador, sin commit ni rollback.
def _embed_chunks_lazy(
    session: Session, chunks: list[DocumentChunk], settings: Settings, embedder: EmbeddingClient
) -> None:
    """Vectoriza fragmentos pendientes si el servicio responde; si no, quedan
    con embedded_at NULL para el reintento perezoso (decisión 20)."""
    pending = [c for c in chunks if c.embedded_at is None]
    if not pending:
        return
    vectors = embedder.embed([c.content for c in pending])
    if vectors is None:
        return
    # Asociamos los vectores por posición con zip.
    for chunk, vector in zip(pending, vectors):
        insert_chunk_vector(session, chunk.id, vector)
        mark_embedded(chunk)


## @brief Reconcilia el documento y sus fragmentos con el Markdown y confirma la ingesta.
# @details Valida la ruta y calcula doc_hash sobre el texto literal. Si coinciden
# el hash y CHUNKER_VERSION, reutiliza los fragmentos y reintenta sus vectores pendientes.
# Si el documento reaparece, restaura las preguntas suspendidas por origen y programa
# su proyección. En la reconciliación completa consume una ocurrencia por hash,
# retira los fragmentos sobrantes y suspende sus preguntas activas sin borrar su historial.
# @param session Sesión de escritura; el commit incluye sus cambios pendientes previos.
# @param course Curso persistido del documento.
# @param relative_path Ruta dentro del curso, usada como clave junto con course.id.
# @param markdown Texto fuente completo que se indexa; el archivo de entrada no se escribe.
# @param material_type Clasificación que se guarda, salvo en la salida unchanged.
# @param settings Configuración de rutas, hashes, tamaños y proyecciones.
# @param embedder Cliente de vectores; una respuesta None permite continuar la ingesta.
# @return Tupla (Document, outcome), con outcome new, changed o unchanged.
# La reconciliación completa expira la relación chunks para recargarla después.
# @exception UnsafePathError Si la ruta o el slug incumplen el confinamiento del curso.
# @exception UnicodeEncodeError Si el Markdown literal no puede codificarse en UTF-8.
# @exception SQLAlchemyError Si falla la reserva de escritura, una consulta, flush, vectores o commit.
# @note Hace commit incluso en unchanged, sin rollback propio. La reconciliación
# completa programa proyección si había fragmentos anteriores; projection_dirty
# permite reintentar la publicación tras el commit. Conserva los estados de repaso.
def ingest_document(
    session: Session,
    course: Course,
    relative_path: str,
    markdown: str,
    material_type: str,
    settings: Settings,
    embedder: EmbeddingClient,
) -> tuple[Document, str]:
    """Idempotente. Devuelve (documento, outcome) con outcome en
    "unchanged" | "new" | "changed". Al re-trocear un documento editado
    suspende las preguntas de los fragmentos desaparecidos."""
    validate_relative(relative_path)
    course_path(settings, course.slug, relative_path)
    # Reservamos la escritura antes de consultar el documento.
    begin_write(session)
    doc_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    document = session.execute(
        select(Document).where(
            Document.course_id == course.id, Document.relative_path == relative_path
        )
    ).scalar_one_or_none()

    if document is not None and document.content_hash == doc_hash and document.chunker_version == CHUNKER_VERSION:
        # Reutilizamos los fragmentos vigentes y reintentamos sus vectores pendientes.
        was_deleted = document.deleted_at is not None
        document.deleted_at = None
        current = [chunk for chunk in document.chunks if chunk.retired_at is None]
        _embed_chunks_lazy(session, current, settings, embedder)
        if was_deleted:
            # Restauramos las preguntas cuyo origen vuelve a estar disponible.
            _restore_source_questions(session, document)
            project_document_questions(session, document, settings)
        session.commit()
        return document, "unchanged"

    new_sections = chunk_markdown(markdown, settings)

    outcome = "changed"
    if document is None:
        document = Document(
            course_id=course.id,
            relative_path=relative_path,
            material_type=material_type,
            content_hash=doc_hash,
        )
        session.add(document)
        session.flush()
        outcome = "new"
    document.content_hash = doc_hash
    document.chunker_version = CHUNKER_VERSION
    document.material_type = material_type
    document.deleted_at = None
    old_chunks = list(document.chunks)
    # Reservamos una cola por hash para conservar sus ocurrencias repetidas.
    available = defaultdict(deque)
    ## @brief Prioriza las ocurrencias vigentes al ordenar los fragmentos anteriores.
    # @details Ordena las vigentes por ordinal y las retiradas por ID; desempata por ID.
    # @param c Fragmento anterior que se ordena.
    # @return Tupla (está_retirado, ordinal_o_id, id) usada por sorted.
    for chunk in sorted(old_chunks, key=lambda c: (
        c.retired_at is not None, c.ordinal if c.retired_at is None else c.id, c.id,
    )):
        available[chunk.content_hash].append(chunk)
    # Reservamos desde temporary_floor hacia abajo una banda de ordinales sin colisiones.
    temporary_floor = min([0] + [min(c.ordinal, -c.id) for c in old_chunks]) - len(old_chunks) - 1
    for i, chunk in enumerate(old_chunks):
        chunk.ordinal = temporary_floor - i
    session.flush()

    chunks = []
    for ordinal, section in enumerate(new_sections):
        # Consumimos una ocurrencia del mismo hash para cada sección nueva.
        section_hash = content_hash(section.content, settings)
        chunk = available[section_hash].popleft() if available[section_hash] else None
        if chunk is None:
            chunk = DocumentChunk(document_id=document.id, content_hash=section_hash)
            session.add(chunk)
        elif chunk.content != section.content:
            # Invalidamos el vector si cambia el texto aunque coincida el hash normalizado.
            _remove_chunk_vector(session, chunk)
        if chunk.id is not None and (chunk.content != section.content or chunk.heading_path != section.heading_path):
            # Invalidamos los trabajos si cambia el contenido o la ruta de encabezados.
            _invalidate_chunk_jobs(session, chunk)
        chunk.ordinal = ordinal
        chunk.content = section.content
        chunk.heading_path = section.heading_path
        chunk.retired_at = None
        chunks.append(chunk)

    # Reunimos en retained los IDs persistidos que siguen vigentes.
    retained = {chunk.id for chunk in chunks if chunk.id is not None}
    for chunk in old_chunks:
        if chunk.id in retained:
            continue
        # Asignamos -chunk.id y conservamos el texto y la procedencia histórica.
        chunk.ordinal = -chunk.id
        if chunk.retired_at is None:
            chunk.retired_at = utcnow()
            _remove_chunk_vector(session, chunk)
            _invalidate_chunk_jobs(session, chunk)
            for question in session.scalars(select(Question).where(
                Question.chunk_id == chunk.id, Question.status == "active",
            )):
                question.status = "suspended"
                question.source_suspended = True
    session.flush()
    _restore_source_questions(session, document)
    _embed_chunks_lazy(session, chunks, settings, embedder)
    if old_chunks:
        # Programamos la proyección para publicarla después del commit.
        project_document_questions(session, document, settings)
    session.commit()
    session.expire(document, ["chunks"])
    return document, outcome


## @brief Elimina el vector de un fragmento y lo marca pendiente de vectorización.
# @details Borra vec_chunks por rowid=chunk.id y limpia embedded_at, aunque no hubiera vector.
# @param session Sesión donde se borra el vector.
# @param chunk Fragmento persistido que queda pendiente de vectorización.
# @exception SQLAlchemyError Si falla el DELETE sobre vec_chunks.
# @note Acumula los cambios sin commit ni rollback.
def _remove_chunk_vector(session: Session, chunk: DocumentChunk) -> None:
    session.execute(text("DELETE FROM vec_chunks WHERE rowid=:id"), {"id": chunk.id})
    chunk.embedded_at = None


## @brief Invalida los trabajos de un fragmento retirado o modificado.
# @details Pasa a failed los trabajos pending, claimed o failed con invalidated_at vacío.
# Registra fecha y motivo de invalidación y limpia lease_expires_at.
# @param session Sesión que consulta y modifica los trabajos.
# @param chunk Fragmento persistido cuyo origen dejó de ser válido.
# @exception SQLAlchemyError Si falla la consulta o un autoflush asociado.
# @note Conserva el historial de trabajos y deja el commit al llamador.
def _invalidate_chunk_jobs(session: Session, chunk: DocumentChunk) -> None:
    for job in session.scalars(select(Job).where(
        Job.chunk_id == chunk.id, Job.status.in_(["pending", "claimed", "failed"]),
        Job.invalidated_at.is_(None),
    )):
        job.status = "failed"
        job.invalidated_at = utcnow()
        job.error = "origen del trabajo retirado o modificado"
        job.lease_expires_at = None


## @brief Reactiva las preguntas suspendidas por origen cuando este vuelve a estar disponible.
# @details Examina asociaciones directas y por fragmento, incluidas las históricas.
# Exige source_suspended, status suspended y un documento sin deleted_at;
# si hay chunk_id, exige además un fragmento existente sin retired_at.
# Al reactivar, limpia source_suspended; las suspensiones manuales se conservan.
# @param session Sesión que consulta las preguntas y sus fragmentos.
# @param document Documento cuyo origen se comprueba.
# @exception SQLAlchemyError Si falla la consulta de preguntas o la carga de un fragmento.
# @note Deja el commit al llamador y conserva question_states y el historial de repaso.
def _restore_source_questions(session: Session, document: Document) -> None:
    for question in document_questions(session, document):
        # Seleccionamos las preguntas suspendidas por pérdida de origen.
        if not question.source_suspended or question.status != "suspended":
            continue
        chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
        # Comprobamos la disponibilidad del documento y del fragmento, si lo hay.
        if document.deleted_at is None and (question.chunk_id is None or (chunk and chunk.retired_at is None)):
            question.status = "active"
            question.source_suspended = False


## @brief Encola y confirma un lote manual de generación para fragmentos vigentes.
# @details Omite documentos ausentes o eliminados y fragmentos retirados.
# Evita otro generate_chunk pending o claimed para el mismo chunk.id; los fallidos
# y completados permiten un nuevo trabajo. generation_payload captura foco, contexto
# y preguntas a evitar; cada alta usa priority_manual y se envía con flush.
# @param session Sesión cuyo contenido pendiente se confirma junto con el lote.
# @param document_ids IDs solicitados, con posibles repeticiones.
# @param settings Configuración de prioridad y contexto de generación.
# @return Número de trabajos nuevos confirmados.
# @exception SQLAlchemyError Si falla la reserva de escritura, consultas, contexto SQL, flush o commit.
# @note Hace commit aunque no encole trabajos, sin rollback propio ni llamada al modelo.
def enqueue_generation(
    session: Session, document_ids: list[int], settings: Settings
) -> int:
    """Confirmación manual por lote (decisión 9): encola un generate_chunk por
    fragmento sin trabajo pendiente/idéntico ya encolado."""
    from .generation import generation_payload
    begin_write(session)
    enqueued = 0
    # Recorremos los IDs sin repeticiones y en su orden de entrada.
    for document_id in dict.fromkeys(document_ids):
        document = session.get(Document, document_id)
        if document is None or document.deleted_at is not None:
            continue
        for chunk in document.chunks:
            if chunk.retired_at is not None:
                continue
            # Comprobamos si el fragmento ya tiene un generate_chunk pendiente o reclamado.
            already = session.execute(
                select(Job).where(
                    Job.type == "generate_chunk",
                    Job.chunk_id == chunk.id,
                    Job.status.in_(["pending", "claimed"]),
                ).limit(1)
            ).scalar_one_or_none()
            if already is not None:
                continue
            session.add(Job(
                type="generate_chunk",
                course_id=document.course_id,
                chunk_id=chunk.id,
                payload=generation_payload(session, document, chunk, settings),
                priority=settings.priority_manual,
            ))
            session.flush()
            enqueued += 1
    session.commit()
    return enqueued


## @brief Reescanea los cursos en disco y reconcilia documentos nuevos, editados o desaparecidos.
# @details Crea courses si falta y recorre sus directorios en orden, validando slugs
# y rutas. Lee nombre y descripción de course.yaml; usa slug y cadena vacía por defecto.
# Sustituye por un mapa vacío los valores YAML que se evalúan como falsos.
# Ingiere los *.md de MATERIAL_SUBDIRS y registra los pares (course.id, ruta) visitados.
# Si un documento no visitado tampoco existe en disco y aún no tiene deleted_at,
# lo marca eliminado, suspende sus preguntas activas por origen, elimina vectores,
# invalida trabajos y programa su proyección.
# @param session Sesión compartida por las ingestas y la revisión de desapariciones.
# @param settings Configuración del almacén, troceado, hashes y proyecciones.
# @param embedder Cliente que obtiene vectores durante cada ingesta.
# @return Contadores courses, documents_new, documents_changed y documents_gone;
# courses cuenta solo los cursos creados.
# @exception UnsafePathError Si un slug, una ruta o un enlace simbólico incumple las reglas del almacén.
# @exception ValueError Si los metadatos efectivos no son un mapa, el nombre está vacío
# o no es texto, o la descripción no es texto.
# @exception YAMLError Si safe_load no puede interpretar course.yaml.
# @exception OSError Si falla la creación de directorios, el recorrido o la lectura.
# @exception UnicodeError Si falla la decodificación de archivos o la codificación del Markdown.
# @exception SQLAlchemyError Si falla la reserva de escritura, una consulta, flush o commit.
# @note Cada ingest_document hace commit y el commit final confirma lo restante.
# Un error posterior puede dejar ingestas y metadatos previos confirmados; no hay rollback propio.
# Conserva las preguntas y sus estados de repaso; la generación requiere confirmación manual.
def rescan(
    session: Session, settings: Settings, embedder: EmbeddingClient
) -> dict:
    """Detección manual de archivos copiados por el explorador (decisión 8)."""
    import yaml

    stats = {"courses": 0, "documents_new": 0, "documents_changed": 0, "documents_gone": 0}
    courses_dir = data_path(settings, "courses")
    courses_dir.mkdir(parents=True, exist_ok=True)

    # Registramos la presencia por curso y ruta relativa en seen_paths.
    seen_paths: set[tuple[int, str]] = set()
    for course_dir in sorted(p for p in courses_dir.iterdir() if p.is_dir()):
        slug = course_dir.name
        validate_slug(slug)
        course_path(settings, slug)
        begin_write(session)
        course = session.execute(
            select(Course).where(Course.slug == slug)
        ).scalar_one_or_none()
        meta_path = course_path(settings, slug, "course.yaml")
        name, description = slug, ""
        if meta_path.exists():
            meta = yaml.safe_load(meta_path.read_text()) or {}
            if not isinstance(meta, dict) or not isinstance(meta.get("name", slug), str) or not meta.get("name", slug).strip() or not isinstance(meta.get("description", ""), str):
                raise ValueError("course.yaml inválido")
            name = meta.get("name", slug)
            description = meta.get("description", "")
        if course is None:
            course = Course(slug=slug, name=name, description=description)
            session.add(course)
            session.flush()
            stats["courses"] += 1
        elif meta_path.exists():
            course.name, course.description = name, description

        for material_type, subdir in MATERIAL_SUBDIRS.items():
            input_dir = course_path(settings, slug, f"input/{subdir}")
            if not input_dir.is_dir():
                continue
            for md_file in sorted(input_dir.rglob("*.md")):
                relative_path = str(md_file.relative_to(course_dir))
                source = course_path(settings, slug, relative_path)
                begin_write(session)
                seen_paths.add((course.id, relative_path))
                _, outcome = ingest_document(
                    session, course, relative_path, source.read_text(encoding="utf-8"),
                    material_type, settings, embedder,
                )
                if outcome == "new":
                    stats["documents_new"] += 1
                elif outcome == "changed":
                    stats["documents_changed"] += 1

    documents = session.execute(select(Document)).scalars().all()
    for document in documents:
        if (document.course_id, document.relative_path) in seen_paths:
            continue
        file_path = course_path(settings, document.course.slug, document.relative_path)
        # Comprobamos también en disco las rutas que no hemos recorrido.
        if file_path.exists():
            continue
        if document.deleted_at is not None:
            continue
        # Marcamos la desaparición para suspender las preguntas de forma reversible.
        document.deleted_at = utcnow()
        for question in document_questions(session, document):
            if question.status == "active":
                question.status = "suspended"
                question.source_suspended = True
        for chunk in document.chunks:
            _remove_chunk_vector(session, chunk)
            _invalidate_chunk_jobs(session, chunk)
        project_document_questions(session, document, settings)
        stats["documents_gone"] += 1
    session.commit()
    return stats
