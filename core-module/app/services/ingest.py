## @file ingest.py
# @brief Indexa el Markdown fuente y reconcilia documentos, fragmentos y procedencia de preguntas.
# @details El Markdown de entrada es la fuente de verdad del material; la base de datos
# es su índice derivado. El flujo separa el troceado, la reconciliación por ocurrencias
# de hash, la vectorización diferida y la generación que exige confirmación manual.
# Los fragmentos retirados conservan identidad e historial, y solo se restauran las
# preguntas suspendidas por pérdida de origen cuando dicho origen vuelve a existir.
# @note La ingesta y el encolado confirman sus transacciones. El reescaneo puede dejar
# commits parciales; las proyecciones se programan en SQLite y se publican tras el commit.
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

## @brief Parser Markdown compartido para localizar encabezados y límites de bloques sin renderizar el texto
# fuente.
# @details Sus mapas expresan índices de líneas físicas usados por el troceado;
# las zonas matemáticas se protegen mediante una detección adicional del módulo.
_md = MarkdownIt()


## @brief Obtiene la representación normalizada usada para comparar contenido de fragmentos.
# @details Descompone Unicode con NFKD, convierte a minúsculas, elimina caracteres
# ajenos a letras, números, guion bajo y espacios mediante la expresión regular,
# y compacta cualquier secuencia de espacios. Los signos y marcas combinantes
# excluidos por la expresión desaparecen; no se pretende conservar el texto visible.
# @param text Texto original del fragmento, que no se modifica en el llamador.
# @return Cadena normalizada sin espacios en los extremos, posiblemente vacía.
# @note Es una transformación pura; no escribe archivos ni modifica la sesión.
def normalize_text(text: str) -> str:
    # La normalización descompone Unicode, pasa a minúsculas y elimina puntuación antes de compactar espacios.
    text = unicodedata.normalize("NFKD", text).lower()
    text = re.sub(r"[^\w\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


## @brief Calcula la identidad SHA-256 de un fragmento según la política de normalización.
# @details Si settings.hash_normalized está activo, aplica normalize_text antes
# de codificar en UTF-8; en caso contrario usa el contenido literal. La ruta y
# el ordinal no participan en el hash, por lo que varias ocurrencias pueden
# compartirlo y deben reconciliarse sin perder su multiplicidad.
# @param text Contenido completo del fragmento que se desea identificar.
# @param settings Configuración que selecciona el uso de texto normalizado o literal.
# @return Resumen SHA-256 hexadecimal de 64 caracteres.
# @exception UnicodeEncodeError Si el texto que llega a la codificación UTF-8 contiene sustitutos inválidos.
# @note No equivale al hash global del documento, que siempre usa el Markdown literal.
def content_hash(text: str, settings: Settings) -> str:
    # El hash del fragmento depende solo de su contenido, normalizado si lo indica la configuración.
    if settings.hash_normalized:
        text = normalize_text(text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


## @brief Estima el tamaño del texto mediante una cuenta sencilla de caracteres.
# @details Divide len(text) entre cuatro con división entera y aplica un mínimo
# de uno. La estimación orienta el empaquetado; no consulta un tokenizador ni
# garantiza el número de tokens que utilizará un modelo concreto.
# @param text Texto cuyo tamaño se aproxima, incluida la cadena vacía.
# @return Entero mayor o igual que uno, calculado como max(1, len(text) // 4).
# @note No realiza llamadas externas ni altera el contenido recibido.
def estimate_tokens(text: str) -> int:
    # Aproximación sin tokenizador: ~4 caracteres por token.
    return max(1, len(text) // 4)


## @brief Transporta una sección de Markdown junto con su ruta de encabezados.
# @details La dataclass relaciona el cuerpo que se indexará con su contexto
# jerárquico. Una ruta vacía representa contenido anterior al primer encabezado;
# distintos fragmentos pueden compartir ruta y contenido sin representar la misma
# ocurrencia. El constructor generado recibe heading_path y content, sin validarlos.
# @note Parámetro de construcción: heading_path Ruta de títulos separados por « > », o cadena vacía para el preámbulo.
# @note Parámetro de construcción: content Texto fuente de la sección o del fragmento empaquetado.
# @note Es un contenedor mutable en memoria; no representa una fila persistente.
@dataclass
class Section:
    ## @brief Contexto jerárquico de títulos unido por « > »; vacío si el texto pertenece al preámbulo.
    # @details Acompaña al fragmento para conservar su procedencia estructural y
    # restringir fusiones; no participa en content_hash ni identifica una ocurrencia.
    heading_path: str
    ## @brief Texto Markdown que se indexará, incluido el encabezado fuente cuando una sección vacía debe
    # conservarse.
    # @details Alimenta el cálculo del hash, la estimación de tamaño y la vectorización;
    # representa texto fuente, con finales normalizados durante el troceado, no HTML renderizado.
    content: str


## @brief Divide Markdown en secciones conservando la jerarquía de sus encabezados.
# @details Analiza tokens, prepara líneas físicas y detecta rangos matemáticos.
# Solo un heading_open de nivel cero, con mapa de líneas y fuera de esos rangos,
# abre sección. heading_stack retiene ancestros de menor nivel; cursor delimita
# el cuerpo pendiente y pending_heading permite conservar encabezados sin cuerpo
# al abrir un hermano o ancestro y al finalizar. Los ancestros vacíos intermedios
# aportan su título a la ruta. El preámbulo recibe una ruta vacía y se omiten cuerpos
# de solo espacios; no se usa el texto renderizado para reconstruir el contenido.
# @param markdown Documento fuente completo que interpretará el parser compartido.
# @return Secciones en orden de aparición, con rutas unidas por « > » y cuerpos sin saltos LF en los extremos.
# @note Normaliza CRLF y CR a LF mediante _source_lines; no escribe ni genera preguntas.
def split_sections(markdown: str) -> list[Section]:
    """Trocea por encabezados manteniendo la ruta (ej. 'Grafos > Recorridos > BFS')."""
    tokens = _md.parse(markdown)
    sections: list[Section] = []
    # La pila conserva niveles y títulos para formar la ruta jerárquica de cada sección.
    heading_stack: list[tuple[int, str]] = []
    lines = _source_lines(markdown)
    math_ranges = _display_math_ranges(lines, tokens)
    # cursor es un índice de línea; los mapas usan inicio incluido y fin excluido, no offsets de bytes.
    cursor = 0
    pending_heading = ""
    for i, token in enumerate(tokens):
        # Solo los encabezados de nivel superior del parser y fuera de matemáticas abren sección.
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
            # Un encabezado sin cuerpo no puede desaparecer al abrir un hermano.
            sections.append(Section(path, pending_heading))
        title = tokens[i + 1].content.strip()
        # Al abrir un encabezado se descartan los niveles de igual o mayor profundidad de la pila.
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


## @brief Separa las líneas físicas del Markdown conservando sus finales LF.
# @details Sustituye CRLF y CR por LF y divide exclusivamente por ese carácter.
# Añade de nuevo LF a todas las partes salvo la última, de modo que la unión
# reproduce exactamente la versión con finales normalizados. No trata separadores
# Unicode como saltos de línea, preservando los índices usados por el parser.
# @param value Texto fuente cuyos finales de línea se quieren homogeneizar.
# @return Lista no vacía de líneas; la última puede ser vacía y carece de LF añadido.
# @note No modifica la cadena original ni elimina espacios del contenido.
def _source_lines(value: str) -> list[str]:
    # Markdown usa líneas físicas LF. No dividir separadores Unicode del texto.
    parts = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [line + "\n" for line in parts[:-1]] + [parts[-1]]


## @brief Localiza intervalos de matemáticas multilínea que deben protegerse frente a cortes.
# @details Los mapas de fence y code_block forman las zonas que no se inspeccionan.
# Fuera de ellas, una línea que empieza por $$ con una sola aparición abre un
# intervalo, al igual que una apertura con barra inversa y corchete sin cierre
# en esa línea. opening conserva el inicio y closing el delimitador esperado;
# una línea posterior que termina en ese cierre completa el intervalo. Si falta
# el cierre, se protege hasta el final. Los límites son índices de línea con
# inicio incluido y fin excluido; no se detectan fórmulas cerradas en una sola línea.
# @param lines Líneas físicas normalizadas y alineadas con los mapas del parser.
# @param tokens Tokens del mismo Markdown, incluidos sus mapas de bloques de código.
# @return Lista ordenada de pares (inicio, fin) para los bloques matemáticos detectados.
# @note Es una detección conservadora de delimitadores, sin evaluar expresiones matemáticas.
def _display_math_ranges(lines: list[str], tokens) -> list[tuple[int, int]]:
    # Los bloques de código se omiten al buscar delimitadores de matemáticas en líneas físicas.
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
        # Un delimitador sin cierre extiende el rango hasta el final de las líneas disponibles.
        ranges.append((opening, len(lines)))
    return ranges


## @brief Obtiene unidades de Markdown que el empaquetado no subdividirá internamente.
# @details Reúne en boundaries el principio, el final y los inicios mapeados de
# tokens de nivel cero. Descarta inicios estrictamente interiores a un rango
# matemático; los bloques del parser también mantienen juntos código y listas.
# Ordena los límites y une las líneas entre cada par consecutivo, conservando
# los espacios y separadores dentro de cada unidad, con finales normalizados a LF.
# @param content Cuerpo de una sección que necesita fragmentarse por bloques.
# @return Bloques consecutivos cuya concatenación reproduce el contenido con finales LF.
# @note No impone una cota de tokens: un bloque indivisible puede superar el máximo configurado.
def _markdown_blocks(content: str) -> list[str]:
    lines = _source_lines(content)
    tokens = _md.parse(content)
    math_ranges = _display_math_ranges(lines, tokens)
    # Los cortes son inicios de bloques del parser, salvo los interiores de un rango matemático.
    boundaries = {0, len(lines)}
    for token in tokens:
        if token.level == 0 and token.map is not None:
            start = token.map[0]
            if not any(begin < start < end for begin, end in math_ranges):
                boundaries.add(start)
    ordered = sorted(boundaries)
    return ["".join(lines[start:end]) for start, end in zip(ordered, ordered[1:])]


## @brief Agrupa secciones pequeñas compatibles y reparte las grandes por bloques completos.
# @details En la primera pasada buffer solo se fusiona con la sección siguiente
# cuando comparten padre y exactamente la misma heading_path, y buffer aún no
# alcanza chunk_min_tokens. Las rutas distintas nunca se fusionan. En la segunda
# pasada, las secciones que exceden chunk_max_tokens se recorren por bloques:
# current acumula hasta que el siguiente bloque superaría la cota y entonces se
# emite. Se preservan orden y ruta; un bloque indivisible puede exceder el máximo,
# y no se garantiza un mínimo para los fragmentos residuales.
# @param sections Secciones de origen ordenadas por aparición en el documento.
# @param settings Configuración con los umbrales estimados chunk_min_tokens y chunk_max_tokens.
# @return Lista de secciones empaquetadas, reutilizando las originales cuando no hace falta reconstruirlas.
# @note No modifica los campos de las secciones recibidas ni persiste fragmentos.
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
        # No fusionar rutas distintas: se perdería el encabezado del buffer.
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
        # Se acumulan bloques enteros: uno que exceda el máximo puede quedar sin subdividir.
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


## @brief Ejecuta el troceado completo del Markdown con la política de tamaño configurada.
# @details Compone split_sections y pack_sections: primero conserva el contexto
# de encabezados y después agrupa o divide los cuerpos por unidades del parser.
# Hereda la protección del código y de las matemáticas multilínea, así como el
# carácter aproximado de las cotas de tokens para bloques indivisibles.
# @param markdown Markdown fuente que se desea indexar, sin sustituirlo por texto renderizado.
# @param settings Configuración de tamaños mínimo y máximo de los fragmentos.
# @return Fragmentos Section ordenados, listos para calcular hashes y reconciliar ocurrencias.
# @note No consulta la base de datos, no vectoriza y no encola generación.
def chunk_markdown(markdown: str, settings: Settings) -> list[Section]:
    # Primero obtiene secciones por encabezados y después las agrupa o divide según el tamaño estimado.
    return pack_sections(split_sections(markdown), settings)


## @brief Intenta vectorizar únicamente fragmentos cuya marca embedded_at sigue vacía.
# @details pending filtra los fragmentos recibidos sin vectorización confirmada.
# Solicita sus contenidos en una sola llamada al embedder; una respuesta None
# conserva todas las marcas para reintentar más tarde. Si hay vectores, zip los
# asocia por posición y cada inserción en vec_chunks precede a mark_embedded.
# El cliente habitual valida cantidad y dimensión; este helper no repite esa
# validación y solo procesa los pares efectivamente devueltos por zip.
# @param session Sesión de la transacción donde se insertan vectores y se actualizan marcas.
# @param chunks Fragmentos persistidos candidatos, con identificador disponible para vec_chunks.
# @param settings Configuración recibida por compatibilidad de la interfaz; el cuerpo no la consulta.
# @param embedder Cliente que devuelve vectores válidos o None si el servicio no está disponible.
# @return None; los vectores y las marcas quedan incorporados a la transacción del llamador.
# @exception SQLAlchemyError Si falla la inserción de un vector en la tabla vec_chunks.
# @note Puede llamar al servicio remoto y ejecutar SQL, pero no hace commit ni rollback.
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
    # zip asocia cada vector por posición; solo esos fragmentos se marcan como vectorizados.
    for chunk, vector in zip(pending, vectors):
        insert_chunk_vector(session, chunk.id, vector)
        mark_embedded(chunk)


## @brief Reconcilia un documento y sus fragmentos con el Markdown recibido y confirma la ingesta.
# @details Valida la ruta antes de reservar escritura y calcula doc_hash sobre
# el Markdown literal. Si coinciden hash y CHUNKER_VERSION, limpia deleted_at,
# reintenta vectores pendientes y, si reapareció el documento, restaura preguntas
# suspendidas por origen y programa su proyección; devuelve unchanged sin retocar
# material_type. En otro caso crea o actualiza el documento y calcula secciones.
# available agrupa por hash colas de ocurrencias, priorizando fragmentos vigentes
# por ordinal y después históricos por ID. Cada sección consume una sola ocurrencia;
# los ordinales pasan primero a una banda negativa temporal para evitar colisiones.
# Reutilizar contenido cambiado invalida el vector, y cambiar contenido o ruta
# invalida trabajos. Los fragmentos sobrantes conservan ID y texto, reciben ordinal
# negativo y, si estaban vigentes, se retiran con suspensión reversible de preguntas
# activas. Solo se restauran suspensiones por origen cuyo documento y fragmento
# vuelven a estar disponibles; no se reinician estados de repaso ni se generan preguntas.
# @param session Sesión de escritura; el commit confirma también cualquier cambio pendiente que ya contenga.
# @param course Curso persistido al que pertenece la ruta relativa del documento.
# @param relative_path Ruta relativa segura dentro del curso, usada como clave junto con course.id.
# @param markdown Texto fuente completo; esta función lo indexa y no escribe el archivo de entrada.
# @param material_type Clasificación que se guarda al crear o reconciliar, excepto en la salida unchanged.
# @param settings Configuración de rutas, hashes, troceado y publicación de proyecciones.
# @param embedder Cliente de vectorización diferida; su indisponibilidad habitual no impide la ingesta.
# @return Tupla (Document, outcome), con outcome igual a new, changed o unchanged; en la rama reconciliada
# expira chunks.
# @exception UnsafePathError Si la ruta, el slug o su resolución incumplen el confinamiento del curso.
# @exception UnicodeEncodeError Si el Markdown literal no puede codificarse como UTF-8 para calcular su hash.
# @exception SQLAlchemyError Si fallan consultas, flush, vectores o el commit de la reconciliación.
# @note Hace commit incluso en unchanged y no ejecuta rollback propio ante errores.
# La rama reconciliada programa proyección cuando había fragmentos anteriores;
# las publicaciones posteriores al commit son reparables mediante projection_dirty.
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
    # La ingesta abre la escritura y confirma aquí; el hash global usa el Markdown sin normalizar.
    begin_write(session)
    doc_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    document = session.execute(
        select(Document).where(
            Document.course_id == course.id, Document.relative_path == relative_path
        )
    ).scalar_one_or_none()

    if document is not None and document.content_hash == doc_hash and document.chunker_version == CHUNKER_VERSION:
        # Sin cambios de contenido ni versión se reutilizan los fragmentos y se reintentan vectores pendientes.
        was_deleted = document.deleted_at is not None
        document.deleted_at = None
        current = [chunk for chunk in document.chunks if chunk.retired_at is None]
        _embed_chunks_lazy(session, current, settings, embedder)
        if was_deleted:
            # La reaparición restaura preguntas suspendidas por su origen y programa su proyección.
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
    # Cada hash tiene una cola de ocurrencias. Primero las vigentes, luego las
    # históricas; nunca convertir un conjunto en correspondencia uno-a-uno.
    available = defaultdict(deque)
    ## @brief Clave del callback de ordenación que prioriza ocurrencias vigentes antes que históricas.
    # @details La tupla sitúa primero retired_at vacío, después ordinal para
    # vigentes o ID para retirados, y finalmente ID para desempatar. Así las
    # colas por hash reutilizan primero la procedencia actual de cada aparición.
    # @param c Fragmento anterior del documento que se está reconciliando.
    # @return Tupla (está_retirado, ordinal_o_id, id) usada por sorted.
    # @note El callback no modifica fragmentos; solo determina el orden de available.
    for chunk in sorted(old_chunks, key=lambda c: (
        c.retired_at is not None, c.ordinal if c.retired_at is None else c.id, c.id,
    )):
        available[chunk.content_hash].append(chunk)
    # Una banda temporal negativa aparta todos los ordinales antes de asignar el nuevo orden.
    temporary_floor = min([0] + [min(c.ordinal, -c.id) for c in old_chunks]) - len(old_chunks) - 1
    for i, chunk in enumerate(old_chunks):
        chunk.ordinal = temporary_floor - i
    session.flush()

    chunks = []
    for ordinal, section in enumerate(new_sections):
        # El ordinal sigue la nueva lista; cada aparición consume como máximo un fragmento del mismo hash.
        section_hash = content_hash(section.content, settings)
        chunk = available[section_hash].popleft() if available[section_hash] else None
        if chunk is None:
            chunk = DocumentChunk(document_id=document.id, content_hash=section_hash)
            session.add(chunk)
        elif chunk.content != section.content:
            # Un hash normalizado puede coincidir aunque cambie el texto que alimentó al vector.
            _remove_chunk_vector(session, chunk)
        if chunk.id is not None and (chunk.content != section.content or chunk.heading_path != section.heading_path):
            # También un cambio de ruta invalida los trabajos de esta procedencia reutilizada.
            _invalidate_chunk_jobs(session, chunk)
        chunk.ordinal = ordinal
        chunk.content = section.content
        chunk.heading_path = section.heading_path
        chunk.retired_at = None
        chunks.append(chunk)

    # Solo los IDs ya persistidos pueden corresponder a fragmentos anteriores que deban conservarse vigentes.
    retained = {chunk.id for chunk in chunks if chunk.id is not None}
    for chunk in old_chunks:
        if chunk.id in retained:
            continue
        # Conserva contenido e ID para la procedencia histórica de preguntas/jobs.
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
        # La intención de proyectar se registra en esta transacción; la publicación se intenta tras el commit.
        project_document_questions(session, document, settings)
    session.commit()
    session.expire(document, ["chunks"])
    return document, outcome


## @brief Elimina el vector de un fragmento y lo marca pendiente de vectorización.
# @details Borra vec_chunks por rowid igual a chunk.id y pone embedded_at a None.
# La eliminación SQL es tolerante a la ausencia de fila; el contenido, el estado
# de retiro y la identidad del fragmento permanecen disponibles para el historial.
# @param session Sesión de la transacción donde se ejecuta el borrado del índice vectorial.
# @param chunk Fragmento persistido cuyo vector ya no representa el origen vigente.
# @return None; el borrado y la marca se aplican a la transacción actual.
# @exception SQLAlchemyError Si falla el DELETE sobre vec_chunks.
# @note No hace commit ni rollback y permite un reintento posterior de vectorización.
def _remove_chunk_vector(session: Session, chunk: DocumentChunk) -> None:
    session.execute(text("DELETE FROM vec_chunks WHERE rowid=:id"), {"id": chunk.id})
    chunk.embedded_at = None


## @brief Invalida trabajos no definitivos asociados a un origen retirado o modificado.
# @details Selecciona por chunk.id trabajos pending, claimed o failed que aún
# tienen invalidated_at vacío. Los pasa a failed, registra la fecha y el motivo
# de invalidación y elimina la caducidad de la concesión. No altera trabajos
# completados ni vuelve a marcar los que ya estaban invalidados.
# @param session Sesión usada para consultar trabajos y acumular sus modificaciones.
# @param chunk Fragmento persistido cuya procedencia dejó de ser válida para esos trabajos.
# @return None; las entidades seleccionadas quedan modificadas en la sesión.
# @exception SQLAlchemyError Si falla la consulta o un autoflush asociado a ella.
# @note No confirma la transacción ni elimina el historial de trabajos.
def _invalidate_chunk_jobs(session: Session, chunk: DocumentChunk) -> None:
    # Solo se invalidan trabajos pendientes, reclamados o fallidos que todavía no tengan marca de invalidación.
    for job in session.scalars(select(Job).where(
        Job.chunk_id == chunk.id, Job.status.in_(["pending", "claimed", "failed"]),
        Job.invalidated_at.is_(None),
    )):
        job.status = "failed"
        job.invalidated_at = utcnow()
        job.error = "origen del trabajo retirado o modificado"
        job.lease_expires_at = None


## @brief Reactiva únicamente preguntas suspendidas por una pérdida de origen ya resuelta.
# @details Recorre tanto preguntas vinculadas directamente al documento como por
# fragmento, incluidos los históricos. Exige source_suspended y status suspended,
# un documento sin deleted_at y, cuando existe chunk_id, un fragmento existente
# sin retired_at. Al restaurar cambia status a active y limpia source_suspended;
# las suspensiones manuales o debidas a la sincronización permanecen intactas.
# @param session Sesión que obtiene preguntas y, cuando procede, su fragmento de origen.
# @param document Documento cuya disponibilidad y procedencias se vuelven a comprobar.
# @return None; las preguntas elegibles quedan activas en la transacción actual.
# @exception SQLAlchemyError Si falla la consulta de preguntas o la carga de un fragmento.
# @note No hace commit ni reinicia question_states, intervalos o historial de repaso.
def _restore_source_questions(session: Session, document: Document) -> None:
    for question in document_questions(session, document):
        # Solo restaura suspensiones por origen si el documento no está eliminado.
        # Cuando hay vínculo a fragmento, también exige que exista y no esté retirado.
        if not question.source_suspended or question.status != "suspended":
            continue
        chunk = session.get(DocumentChunk, question.chunk_id) if question.chunk_id else None
        if document.deleted_at is None and (question.chunk_id is None or (chunk and chunk.retired_at is None)):
            question.status = "active"
            question.source_suspended = False


## @brief Confirma manualmente un lote de trabajos de generación para fragmentos vigentes.
# @details Reserva escritura, desduplica document_ids conservando el orden y
# omite documentos ausentes o eliminados y fragmentos retirados. Para cada
# fragmento evita otro generate_chunk pending o claimed; los trabajos fallidos
# o completados no bloquean un nuevo encolado. generation_payload captura foco,
# contexto y preguntas a evitar; cada alta se envía con flush y prioridad manual.
# @param session Sesión de escritura cuyo contenido pendiente se confirmará junto con el lote.
# @param document_ids Identificadores de documentos solicitados, con posibles repeticiones.
# @param settings Configuración de prioridad y del contexto incluido en los payloads de generación.
# @return Cantidad de trabajos nuevos añadidos y confirmados, sin contar los ya existentes.
# @exception SQLAlchemyError Si fallan la reserva de escritura, consultas, construcción SQL del contexto,
# flush o commit.
# @note Hace un commit al finalizar, incluso si no encola nada; no genera preguntas
# directamente, no llama al modelo y no ejecuta rollback propio si hay un error.
def enqueue_generation(
    session: Session, document_ids: list[int], settings: Settings
) -> int:
    """Confirmación manual por lote (decisión 9): encola un generate_chunk por
    fragmento sin trabajo pendiente/idéntico ya encolado."""
    from .generation import generation_payload
    begin_write(session)
    enqueued = 0
    # Se deduplican documentos conservando su orden de entrada y se omiten los eliminados.
    for document_id in dict.fromkeys(document_ids):
        document = session.get(Document, document_id)
        if document is None or document.deleted_at is not None:
            continue
        for chunk in document.chunks:
            if chunk.retired_at is not None:
                continue
            # La consulta evita otro generate_chunk pendiente o reclamado para este ID de fragmento.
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


## @brief Reescanea manualmente los cursos en disco y reconcilia altas, cambios y desapariciones.
# @details Crea courses si falta y recorre sus directorios en orden, validando
# slugs y rutas. course.yaml aporta solo nombre y descripción del curso y se
# valida como mapa; no sustituye al Markdown fuente de los materiales. Explora
# archivos *.md en los subdirectorios de MATERIAL_SUBDIRS y anota en seen_paths
# cada par (course.id, ruta). Cada ingest_document confirma su propia operación.
# Al terminar compara todos los documentos con seen_paths y con la existencia
# real del archivo: solo una ausencia efectiva aún no marcada fija deleted_at,
# suspende preguntas activas por origen, elimina vectores, invalida trabajos y
# programa proyecciones. No borra preguntas ni reinicia estados de repaso.
# @param session Sesión compartida por las ingestas y la reconciliación final de eliminaciones.
# @param settings Configuración del almacén, el troceado, los hashes y las proyecciones.
# @param embedder Cliente utilizado para reintentar o crear vectores durante cada ingesta.
# @return Contadores courses, documents_new, documents_changed y documents_gone; courses cuenta solo altas de
# curso.
# @exception UnsafePathError Si encuentra slugs, rutas o enlaces simbólicos no permitidos dentro del almacén.
# @exception ValueError Si course.yaml no es un mapa con nombre no vacío y descripción de tipo cadena.
# @exception YAMLError Si course.yaml contiene YAML que safe_load no puede interpretar.
# @exception OSError Si falla la creación de directorios, el recorrido o la lectura de los archivos.
# @exception UnicodeError Si no puede decodificarse un archivo o codificarse el Markdown para su hash.
# @exception SQLAlchemyError Si falla una consulta, un flush o cualquiera de los commits.
# @note No es una transacción global: quedan confirmadas ingestas y metadatos de
# curso previos aunque un archivo posterior falle. El commit final confirma los
# cambios restantes y las desapariciones; no hay rollback propio, watcher ni generación automática.
def rescan(
    session: Session, settings: Settings, embedder: EmbeddingClient
) -> dict:
    """Detección manual de archivos copiados por el explorador (decisión 8)."""
    import yaml

    stats = {"courses": 0, "documents_new": 0, "documents_changed": 0, "documents_gone": 0}
    courses_dir = data_path(settings, "courses")
    courses_dir.mkdir(parents=True, exist_ok=True)

    # La presencia se identifica por curso y ruta relativa; cada llamada de ingesta hace commit.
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
        # No haber recorrido una ruta no implica borrado: se comprueba también si el archivo existe.
        if file_path.exists():
            continue
        if document.deleted_at is not None:
            continue
        # Archivo eliminado: suspender preguntas (reversible), nunca borrarlas.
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
