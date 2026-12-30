## @file models.py
# @brief Define las entidades SQLAlchemy y los vocabularios persistentes del núcleo.
# @details Organiza cursos, documentos, preguntas, aprendizaje, sincronización y trabajos.
# Los servicios normalizan las fechas a UTC sin tzinfo antes de persistirlas.
# @note Los valores default de Python se aplican al persistir; server_default fija valores en SQL.
# Las cascadas ON DELETE requieren claves foráneas activas en la conexión.

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Index,
    String,
    Text,
    UniqueConstraint,
    CheckConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


## @brief Recupera el instante actual en UTC sin tzinfo.
# @details Retira la zona del instante UTC para usarlo en columnas DateTime y sus valores por
# defecto.
# @return datetime UTC sin tzinfo, con la precisión de microsegundos disponible.
def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


## @brief Reúne los modelos en una base declarativa SQLAlchemy.
# @details Comparte el registro ORM y metadata para crear el esquema, sin declarar una tabla propia.
class Base(DeclarativeBase):
    pass


## @brief Añade fechas de creación y actualización a los modelos que lo heredan.
# @details Usa utcnow en las inserciones y actualizaciones ORM; cada modelo persiste sus columnas.
# @note Son fechas UTC sin tzinfo calculadas en Python, sin triggers ni valores por defecto SQL.
class TimestampMixin:
    ## @brief Registra la fecha de inserción de la entidad.
    # @details Usa utcnow si no se aporta una fecha; no representa una acción histórica importada
    # del cliente.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ## @brief Registra la última modificación de la entidad mediante el ORM.
    # @details Usa utcnow al insertar y onupdate=utcnow al actualizar; las escrituras SQL directas
    # pueden omitirlo.
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


## @brief Agrupa cursos y pondera su participación en el plan diario.
# @details Guarda un nombre único, un peso positivo y la activación del grupo.
class ReviewGroup(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de grupos de repaso.
    __tablename__ = "review_groups"
    ## @brief Exige weight > 0 y evita reutilizar IDs borrados en SQLite.
    # @details positive_group_weight impone el peso positivo; sqlite_autoincrement activa
    # AUTOINCREMENT.
    __table_args__ = (CheckConstraint("weight > 0", name="positive_group_weight"), {"sqlite_autoincrement": True})

    ## @brief Identifica el grupo con una clave primaria autoincremental.
    # @details Course.review_group_id lo referencia; la inicialización reserva id=1 para General.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ## @brief Guarda el nombre único de presentación del grupo.
    name: Mapped[str] = mapped_column(String, unique=True)
    ## @brief Pondera la participación del grupo en el plan diario.
    # @details Es un peso relativo sin unidades, sujeto a weight > 0; no fija un cupo de preguntas.
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    ## @brief Activa la participación del grupo en la planificación automática.
    # @details La selección manual explícita puede incluir grupos deshabilitados.
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


## @brief Conserva la identidad y la organización de un curso.
# @details El slug enlaza la API con su directorio; cada curso pertenece a un grupo y admite varias
# etiquetas.
class Course(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de cursos.
    __tablename__ = "courses"

    ## @brief Identifica el curso con una clave primaria entera.
    # @details Lo referencian materiales, preguntas, trabajos, artefactos y vínculos de etiquetas.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica el curso en las rutas de la API y del almacenamiento.
    # @details Es único e indexado; los servicios validan que sea un segmento seguro para rutas.
    slug: Mapped[str] = mapped_column(String, unique=True, index=True)
    ## @brief Guarda el nombre visible del curso, sin exigir unicidad.
    name: Mapped[str] = mapped_column(String)
    ## @brief Guarda la descripción libre del curso; por defecto, queda vacía.
    description: Mapped[str] = mapped_column(Text, default="")
    ## @brief Asocia el curso a su grupo de planificación.
    # @details Referencia ReviewGroup.id y usa por defecto el grupo General con id=1.
    review_group_id: Mapped[int] = mapped_column(ForeignKey("review_groups.id"), default=1)

    ## @brief Expone las etiquetas del curso mediante el ORM.
    # @details Usa course_tags como tabla secundaria y Tag.courses como relación inversa.
    tags: Mapped[list["Tag"]] = relationship(
        secondary="course_tags", back_populates="courses"
    )


## @brief Conserva una etiqueta compartida entre cursos.
# @details Su nombre es único y CourseTag guarda las asociaciones con los cursos.
class Tag(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de etiquetas.
    __tablename__ = "tags"

    ## @brief Identifica la etiqueta con una clave primaria entera referenciada por CourseTag.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Guarda el nombre único de la etiqueta, sin un catálogo cerrado.
    name: Mapped[str] = mapped_column(String, unique=True)

    ## @brief Expone los cursos asociados a la etiqueta mediante el ORM.
    # @details Usa course_tags como tabla secundaria y Course.tags como relación inversa.
    courses: Mapped[list[Course]] = relationship(
        secondary="course_tags", back_populates="tags"
    )


## @brief Vincula cursos y etiquetas mediante una relación de muchos a muchos.
# @details La clave primaria compuesta impide repetir la pareja course_id y tag_id.
# @note ON DELETE CASCADE elimina el vínculo al borrar un extremo y conserva el otro extremo.
class CourseTag(Base):
    ## @brief Asigna el nombre SQL de la tabla secundaria de cursos y etiquetas.
    __tablename__ = "course_tags"

    ## @brief Identifica el curso del vínculo y forma parte de la clave primaria.
    # @details Referencia Course.id con ON DELETE CASCADE.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    ## @brief Identifica la etiqueta del vínculo y forma parte de la clave primaria.
    # @details Referencia Tag.id con ON DELETE CASCADE.
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


## @brief Carpeta (relativa a la asignatura) donde viven los Apuntes en Markdown.
NOTES_SUBDIR = "input/apuntes"
## @brief Identifica la versión vigente del algoritmo de fragmentación.
# @details La ingesta la compara junto con el hash para decidir si reutiliza o recalcula los
# fragmentos.
# @note Document.chunker_version usa esta constante como default Python; su server_default histórico
# sigue en 1.
CHUNKER_VERSION = 3


## @brief Conserva la procedencia y el estado de un material del curso.
# @details La pareja course_id y relative_path es única; guarda hash, idioma y versión de
# fragmentación.
# La baja lógica conserva el registro y su procedencia.
class Document(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de documentos de origen.
    __tablename__ = "documents"
    ## @brief Impide repetir la pareja course_id y relative_path.
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    ## @brief Identifica el documento con una clave primaria entera.
    # @details La baja lógica conserva el ID y sus referencias desde fragmentos, preguntas y
    # artefactos.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Vincula el documento a su curso mediante una clave foránea indexada.
    # @details Referencia Course.id con ON DELETE CASCADE.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    ## @brief Guarda la ruta del material relativa al directorio del curso.
    # @details Es única junto con course_id; los servicios validan la ruta antes de acceder al
    # disco.
    relative_path: Mapped[str] = mapped_column(String)
    ## @brief Guarda el idioma usado como contexto de generación.
    # @details String(2) reserva dos caracteres y usa es por defecto, sin validar que el código sea
    # reconocido.
    language: Mapped[str] = mapped_column(String(2), default="es")
    ## @brief Identifica la versión del Markdown completo mediante su SHA-256 hexadecimal.
    # @details Usa el texto íntegro en UTF-8, sin hash_normalized ni la fecha del archivo; reserva
    # 64 caracteres.
    content_hash: Mapped[str] = mapped_column(String(64))
    ## @brief Marca la baja lógica del material con una fecha UTC.
    # @details NULL indica que no está dado de baja; la reaparición del material puede limpiar la
    # marca.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Marca la proyección de preguntas en disco pendiente de regeneración.
    # @details Empieza en False, con server_default 0, y permite reintentar la publicación tras
    # confirmar los cambios.
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ## @brief Guarda el diagnóstico de un fallo al proyectar preguntas en disco.
    # @details Admite NULL cuando no hay un diagnóstico registrado.
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Guarda la versión del algoritmo que produjo los fragmentos.
    # @details Usa CHUNKER_VERSION como default Python y 1 como server_default histórico.
    # Una versión distinta de la vigente obliga a recalcular los fragmentos aunque coincida
    # content_hash.
    chunker_version: Mapped[int] = mapped_column(Integer, default=CHUNKER_VERSION, server_default="1")
    ## @brief Título del Apunte (cabecera YAML `title`); vacío si no consta.
    title: Mapped[str] = mapped_column(String, default="", server_default="")
    ## @brief Build que generó el Apunte (H6); nulo si lo subió el usuario. Sin FK hasta que exista note_builds.
    build_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ## @brief Resultado global del lint (ok, warn, error) y su informe por sección.
    lint_status: Mapped[str] = mapped_column(String, default="ok", server_default="ok")
    lint_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    ## @brief Expone el curso propietario mediante la clave foránea course_id.
    course: Mapped[Course] = relationship()
    ## @brief Expone los fragmentos vigentes e históricos ordenados por ordinal.
    # @details Es la inversa de DocumentChunk.document; retired_at distingue los retirados.
    # @note La cascada all, delete-orphan elimina los fragmentos desvinculados de la colección.
    # La ingesta los retira lógicamente para conservar su procedencia.
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan",
        order_by="DocumentChunk.ordinal",
    )


## @brief Conserva un fragmento de origen para vectorizar y generar preguntas.
# @details Guarda Markdown, jerarquía de encabezados y hash; document_id y ordinal forman una pareja
# única.
# La retirada lógica conserva el contenido y sus referencias históricas.
class DocumentChunk(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de fragmentos documentales.
    __tablename__ = "document_chunks"
    ## @brief Impide repetir la pareja document_id y ordinal.
    # @details Admite ordinales negativos para retirar fragmentos y reordenarlos sin colisiones.
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    ## @brief Identifica el fragmento para preguntas, trabajos e índice vectorial.
    # @details Es una clave primaria entera que puede reutilizarse al reconocer contenido y se
    # conserva al retirarlo.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Vincula el fragmento a su documento mediante una clave foránea indexada.
    # @details Referencia Document.id con ON DELETE CASCADE.
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ## @brief Ordena el fragmento dentro del documento.
    # @details Los vigentes se numeran desde cero; los retirados usan -id.
    # La reordenación reserva una banda negativa temporal para respetar la unicidad con document_id.
    ordinal: Mapped[int] = mapped_column(Integer)
    ## @brief Guarda la jerarquía de encabezados como contexto de generación.
    # @details Separa los niveles con « > » y queda vacía si no hay encabezados.
    heading_path: Mapped[str] = mapped_column(String, default="")
    ## @brief Conserva el Markdown fuente para generación, vectorización y procedencia histórica.
    content: Mapped[str] = mapped_column(Text)
    ## @brief Identifica el contenido reutilizable mediante su SHA-256 hexadecimal.
    # @details Reserva 64 caracteres y aplica normalización si hash_normalized está activo.
    # La ingesta empareja ocurrencias del hash; el campo admite repeticiones.
    content_hash: Mapped[str] = mapped_column(String(64))
    ## @brief Registra la fecha UTC de vectorización del fragmento.
    # @details NULL señala contenido pendiente de insertar o actualizar en el índice vectorial.
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Registra cuándo dejó de estar vigente el fragmento, en UTC.
    # @details NULL identifica un fragmento vigente; la retirada permite invalidar trabajos y
    # suspender preguntas asociadas.
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Ruta del encabezado padre; para un fragmento fusionado de hojas hermanas, su propia ruta.
    parent_path: Mapped[str] = mapped_column(String, default="", server_default="")
    ## @brief Parte y total de partes cuando una sección mayor que CHUNK_MAX_TOKENS se subdivide.
    part: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    parts: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    ## @brief Fragmento nuevo que lo sustituye tras una edición (reconciliación por solapamiento).
    superseded_by: Mapped[int | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True)
    ## @brief active, superseded o missing (sin sustituto; sus preguntas quedan suspendidas).
    status: Mapped[str] = mapped_column(String, default="active", server_default="active")

    ## @brief Expone el documento de origen mediante la clave foránea document_id.
    # @details Es la inversa de Document.chunks, cuya colección controla el borrado de huérfanos.
    document: Mapped[Document] = relationship(back_populates="chunks")


class Source(Base):
    """Archivo original inmutable y resultado de su extracción."""
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("course_id", "content_hash"),
                      CheckConstraint("kind = 'upload'", name="source_kind"),
                      CheckConstraint("role IN ('base', 'reference')", name="source_role"),
                      CheckConstraint("extract_status IN ('ok', 'rejected')", name="source_extract_status"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String, default="upload", server_default="upload")
    role: Mapped[str] = mapped_column(String)
    original_name: Mapped[str] = mapped_column(String)
    media_type: Mapped[str] = mapped_column(String)
    relative_dir: Mapped[str] = mapped_column(String)
    content_hash: Mapped[str] = mapped_column(String(64))
    extractor: Mapped[str] = mapped_column(String)
    extract_status: Mapped[str] = mapped_column(String)
    extract_warnings: Mapped[list] = mapped_column(JSON)
    text_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    course: Mapped[Course] = relationship()
    units: Mapped[list["SourceUnit"]] = relationship(back_populates="source", cascade="all, delete-orphan", order_by="SourceUnit.ordinal")


class SourceUnit(Base):
    """Unidad estructural de texto extraído, con procedencia de página opcional."""
    __tablename__ = "source_units"
    __table_args__ = (UniqueConstraint("source_id", "ordinal"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    heading_path: Mapped[str] = mapped_column(String, default="")
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    tokens: Mapped[int] = mapped_column(Integer)
    inventory: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    integrated_build_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source: Mapped[Source] = relationship(back_populates="units")


BUILD_STATUSES = ("queued", "inventory", "planning", "outline_ready", "refs", "writing",
                  "linting", "verifying", "fixing", "ready", "failed", "cancelled")
BUILD_MODES = ("identity", "synthesis", "integrate")


class NoteBuild(Base):
    """Conserva el estado y los resultados de una construcción de apuntes."""
    __tablename__ = "note_builds"
    __table_args__ = (
        CheckConstraint("mode IN ('identity', 'synthesis', 'integrate')", name="note_build_mode"),
        CheckConstraint("status IN ('queued', 'inventory', 'planning', 'outline_ready', 'refs', 'writing', "
                        "'linting', 'verifying', 'fixing', 'ready', 'failed', 'cancelled')", name="note_build_status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="queued")
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    outline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NoteBuildSource(Base):
    """Relaciona las fuentes seleccionadas con su orden dentro del build."""
    __tablename__ = "note_build_sources"
    __table_args__ = (UniqueConstraint("build_id", "ordinal"),)
    build_id: Mapped[int] = mapped_column(ForeignKey("note_builds.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer)


class BuildSectionUnit(Base):
    """Relaciona una sección del apunte con las unidades que la alimentaron."""
    __tablename__ = "build_section_units"
    __table_args__ = (CheckConstraint("kind IN ('base', 'reference')", name="build_section_unit_kind"),)
    build_id: Mapped[int] = mapped_column(ForeignKey("note_builds.id", ondelete="CASCADE"), primary_key=True)
    section_path: Mapped[str] = mapped_column(String, primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("source_units.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String)


## @brief Enumera los estados editoriales de una pregunta.
# @details active permite el repaso; suspended y retired lo excluyen.
# Question.status usa este vocabulario sin un Enum SQL; CARD_STATES describe el aprendizaje.
QUESTION_STATUSES = ("pending_verification", "active", "flagged", "suspended", "retired")


## @brief Conserva una pregunta, su contenido y su procedencia editorial.
# @details Usa un UUID textual y referencias opcionales a fragmento y documento.
# QuestionState guarda por separado el estado de aprendizaje.
class Question(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de preguntas.
    __tablename__ = "questions"
    ## @brief Como mucho un artefacto de cada tipo por nodo conceptual (grafo de conocimiento, G2).
    __table_args__ = (Index("uq_questions_node_type", "node_id", "type", unique=True,
                            sqlite_where=text("node_id IS NOT NULL")),)

    ## @brief Identifica la pregunta mediante un UUID textual.
    # @details Es una clave primaria String(36); el default Python genera un uuid4 por inserción.
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    ## @brief Vincula la pregunta a su curso mediante una clave foránea indexada.
    # @details Referencia Course.id con ON DELETE CASCADE.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    ## @brief Vincula la pregunta a su fragmento de origen, si lo tiene.
    # @details Referencia DocumentChunk.id con ON DELETE SET NULL para conservar la pregunta y sus
    # repasos.
    # La retirada lógica del fragmento mantiene el vínculo.
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Conserva el documento de origen aunque no haya un fragmento concreto.
    # @details Es una clave foránea opcional e indexada hacia Document.id con ON DELETE SET NULL.
    source_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ## @brief Distingue las suspensiones causadas por una fuente no vigente.
    # @details Empieza en False, con server_default 0; permite restaurar preguntas al reaparecer su
    # fuente
    # sin confundirlas con suspensiones manuales o del juez.
    source_suspended: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ## @brief Identifica el formato de la pregunta; por defecto, mcq.
    # @details La planificación admite opción múltiple; la columna no restringe los formatos en SQL.
    type: Mapped[str] = mapped_column(String, default="mcq")
    ## @brief Guarda el contenido estructurado de la pregunta como JSON.
    # @details El contrato MCQ usa statement, answer y distractors, con explanation opcional.
    # Los servicios exigen enunciado y opciones no vacíos, opciones distintas y suficientes
    # distractores.
    payload: Mapped[dict] = mapped_column(JSON)
    ## @brief Guarda el estado editorial definido por QUESTION_STATUSES.
    # @details Empieza en active y está indexado; el plan exige además contenido y estado de
    # aprendizaje válidos.
    status: Mapped[str] = mapped_column(String, default="active", index=True)
    ## @brief Registra la fecha UTC de vectorización del enunciado.
    # @details NULL permite localizar preguntas pendientes de vectorizar o reintentar.
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Ejecución del Worker que generó la pregunta; nulo en las importadas (N10).
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True)
    ## @brief generated (producida por el pipeline) o imported (banco externo).
    origin: Mapped[str] = mapped_column(String, default="generated", server_default="generated")
    ## @brief Versión del contenido; sube cuando una marca del usuario provoca una corrección (N28).
    payload_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    ## @brief Pregunta que esta sustituye cuando la corrección cambió la respuesta correcta (FSRS desde cero).
    replaces_id: Mapped[str | None] = mapped_column(ForeignKey("questions.id", ondelete="SET NULL"), nullable=True)
    ## @brief Nodo conceptual del que deriva esta pregunta; nulo en las preguntas anteriores al grafo.
    node_id: Mapped[str | None] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True, index=True)
    ## @brief Ids de las preguntas activas de las que depende esta (prerrequisitos efectivos, aplanados por transparencia).
    # @details Los calcula `services/prerequisites.py` al cambiar el grafo; `None` equivale a lista vacía. Es lo único del
    # grafo que conoce la app: ver GRAFO.md §8.2.
    prerequisites: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    ## @brief Etiqueta «estate atento» derivada de su nodo: `inferred`, `external` o `conflict` (None si no hay).
    attention: Mapped[str | None] = mapped_column(String, nullable=True)
    ## @brief Marcas del usuario rechazadas por el revisor; una segunda marca tras un rechazo retira la pregunta.
    flag_rejections: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    ## @brief Expone el estado de aprendizaje de la pregunta mediante el ORM.
    # @details Es la inversa escalar de QuestionState.question; la clave primaria compartida limita
    # a una fila por pregunta.
    # @note La cascada all, delete-orphan elimina el estado con la pregunta o al desvincularlo.
    # La relación no crea QuestionState automáticamente.
    state: Mapped["QuestionState"] = relationship(
        back_populates="question", cascade="all, delete-orphan", uselist=False
    )


## @brief Enumera las fases de aprendizaje usadas por FSRS.
# @details new indica una pregunta sin estrenar; learning, aprendizaje; review, repaso; relearning,
# reaprendizaje.
# QuestionState.state y CardState usan este vocabulario, independiente del estado editorial.
CARD_STATES = ("new", "learning", "review", "relearning")


## @brief Guarda el estado mutable de aprendizaje de una pregunta.
# @details Comparte la clave primaria con Question y conserva parámetros FSRS, contadores y fechas.
# El replay lo reconstruye desde ReviewLog.
# @note Los servicios validan rangos y coherencia; las columnas no declaran CheckConstraint.
class QuestionState(Base):
    ## @brief Asigna el nombre SQL de la tabla de estados de aprendizaje.
    __tablename__ = "question_states"

    ## @brief Comparte la clave primaria con la pregunta para limitar a un estado por pregunta.
    # @details Referencia Question.id con ON DELETE CASCADE.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    ## @brief Guarda la estabilidad de memoria estimada por FSRS, en días.
    # @details El valor inicial 0.0 corresponde a una pregunta todavía sin inicializar.
    stability: Mapped[float] = mapped_column(Float, default=0.0)
    ## @brief Guarda la dificultad de aprendizaje estimada por FSRS, sin unidades.
    # @details Parte de 0.0 en preguntas nuevas; FSRSScheduler calcula valores entre 1 y 10.
    # @note La columna no impone ese intervalo en SQL; la valoración de respuesta usa la escala de 1
    # a 4.
    difficulty: Mapped[float] = mapped_column(Float, default=0.0)
    ## @brief Guarda el próximo vencimiento de repaso, en UTC e indexado.
    # @details Admite NULL en preguntas nuevas; el plan exige una fecha definida y no futura en las
    # ya repasadas.
    due: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    ## @brief Guarda la fase de aprendizaje definida por CARD_STATES.
    # @details Empieza en new; un estado nuevo coherente tiene reps=0 y last_review ausente.
    state: Mapped[str] = mapped_column(String, default="new")
    ## @brief Cuenta los repasos aplicados al estado, incluidos los fallos.
    # @details Empieza en cero; FSRSScheduler.schedule suma uno y el replay recalcula el total desde
    # el historial y la base heredada.
    reps: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Cuenta las valoraciones again aplicadas por el planificador.
    # @details Empieza en cero y suma cada fallo, también en learning y relearning.
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Conserva el instante UTC del último repaso aplicado.
    # @details NULL indica ausencia de repaso; FSRS mide desde la respuesta del cliente los días
    # transcurridos.
    last_review: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Primer acierto de la pregunta; desbloquea a los nodos que dependen de ella (monótono).
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Resultado de la última respuesta, para propagar un fallo al padre inmediato.
    last_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    ## @brief Expone la pregunta mediante la clave primaria y foránea question_id.
    # @details Es la relación inversa de Question.state.
    question: Mapped[Question] = relationship(back_populates="state")


## @brief Enumera las valoraciones textuales registradas en los repasos.
# @details again indica fallo; hard, good y easy clasifican los aciertos según los umbrales de
# tiempo de Settings.
RATINGS = ("again", "hard", "good", "easy")
## @brief Traduce las valoraciones textuales a la escala numérica del planificador.
# @details El replay usa again=1, hard=2, good=3 y easy=4.
RATING_VALUES = {"again": 1, "hard": 2, "good": 3, "easy": 4}


## @brief Conserva un evento de repaso para auditar y reconstruir el progreso.
# @details El UUID del cliente evita duplicar reenvíos offline; rating y scheduler_version permiten
# reproducir el efecto.
# Separa la fecha de respuesta de la de recepción para reconstruir la cronología del estudio.
class ReviewLog(Base):
    ## @brief Asigna el nombre SQL de la tabla de eventos de repaso.
    __tablename__ = "review_logs"

    ## @brief Identifica el evento mediante el UUID enviado por el cliente.
    # @details Es una clave primaria String(36) sin generador por defecto; los servicios la usan
    # para evitar duplicar reenvíos.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ## @brief Vincula el evento a la pregunta repasada mediante una clave foránea indexada.
    # @details Referencia Question.id con ON DELETE CASCADE, incluido el historial al borrar
    # físicamente la pregunta.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    ## @brief Conserva la valoración textual aplicada al planificador, según RATINGS.
    # @details El replay usa este valor y RATING_VALUES, sin recalcularlo con umbrales posteriores.
    rating: Mapped[str] = mapped_column(String)
    ## @brief Registra si la respuesta fue correcta para auditoría y estadísticas.
    correct: Mapped[bool] = mapped_column(Boolean)
    ## @brief Guarda el tiempo de respuesta en milisegundos.
    # @details Se compara con Settings.fsrs_fast_ms y Settings.fsrs_slow_ms; los servicios validan
    # la entrada.
    elapsed_ms: Mapped[int] = mapped_column(Integer)
    ## @brief Registra el instante de respuesta del cliente, normalizado a UTC sin tzinfo.
    # @details Ordena el replay y determina el día local de cuotas y estadísticas, aunque el envío
    # llegue después.
    reviewed_at: Mapped[datetime] = mapped_column(DateTime)
    ## @brief Registra cuándo recibió el servidor el evento, en UTC.
    # @details Usa utcnow por defecto; una desconexión puede retrasarlo respecto a reviewed_at.
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ## @brief Identifica las reglas del planificador usadas en el repaso.
    # @details Usa flashback-fsrs-5-v1 como default Python y server_default; el replay comprueba su
    # compatibilidad.
    scheduler_version: Mapped[str] = mapped_column(String, default="flashback-fsrs-5-v1",
                                                   server_default="flashback-fsrs-5-v1")


## @brief Conserva la época del almacén y el secreto de firma de cursores.
# @details La inicialización y los servicios comparten la fila id=1 para detectar cursores ajenos o
# alterados.
# @note El esquema permite otras filas; la inicialización mantiene esa convención.
class SyncMeta(Base):
    ## @brief Asigna el nombre SQL de la tabla de metadatos de sincronización.
    __tablename__ = "sync_meta"
    ## @brief Identifica la fila de metadatos mediante una clave primaria entera.
    # @details Los servicios usan id=1; la columna no fija ese valor por defecto ni lo exige.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica la época del almacén a la que pertenecen los cursores.
    # @details Un cursor de otra base o época exige una nueva descarga inicial.
    epoch: Mapped[str] = mapped_column(String)
    ## @brief Guarda la clave de firma de cursores usada por HMAC-SHA256.
    # @note Es un dato interno del servidor y se excluye de las proyecciones públicas.
    secret: Mapped[str] = mapped_column(String)


## @brief Conserva las versiones históricas de entidades para la sincronización incremental.
# @details Cada secuencia guarda la operación y un payload opcional; SQLite AUTOINCREMENT evita
# reutilizarla.
class SyncChange(Base):
    ## @brief Asigna el nombre SQL de la tabla de cambios incrementales.
    __tablename__ = "sync_changes"
    ## @brief Activa AUTOINCREMENT en SQLite para no reutilizar secuencias borradas.
    __table_args__ = {"sqlite_autoincrement": True}
    ## @brief Ordena globalmente los cambios dentro de la época del almacén.
    # @details Es una clave primaria autoincremental usada como cursor y revisión; puede contener
    # huecos.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ## @brief Identifica el tipo de entidad que debe interpretar el cliente.
    # @details Junto con entity_id permite localizar la entidad y proyectar su payload histórico.
    entity: Mapped[str] = mapped_column(String)
    ## @brief Guarda el identificador textual de la entidad afectada.
    # @details No declara clave foránea para conservar cambios y bajas después de eliminar la
    # entidad.
    entity_id: Mapped[str] = mapped_column(String)
    ## @brief Indica si el cambio publica contenido o elimina una entidad.
    # @details delete se proyecta como una baja; la operación no modifica por sí sola la tabla de
    # origen.
    operation: Mapped[str] = mapped_column(String)
    ## @brief Guarda la instantánea histórica de la entidad como JSON.
    # @details Admite NULL para bajas; al proyectar, una pregunta no repasable también puede
    # convertirse en una baja.
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)


## @brief Enumera los contratos de trabajo reconocidos por el núcleo.
# @details generate_questions genera preguntas; verify_questions las verifica; fix_question corrige las
# rechazadas; journal_compact compacta el diario de la asignatura.
# Job.type usa estos nombres sin un Enum SQL.
JOB_TYPES = (
    "generate_questions",
    "verify_questions",
    "verify_flagged",
    "fix_question",
    "journal_compact",
    "improve_explanation",
    "build_inventory", "build_outline", "build_refs", "build_section", "build_integrate", "build_fix",
    "verify_notes",
    "extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "node_question", "link_parents",
)
## @brief Perfiles del Worker (N8): cada trabajo se atiende con uno.
JOB_PROFILES = ("generate", "build", "verify")
## @brief Perfil que atiende cada tipo de trabajo.
JOB_TYPE_PROFILE = {
    "generate_questions": "generate",
    "verify_questions": "verify",
    "verify_flagged": "verify",
    "fix_question": "generate",
    "journal_compact": "build",
    "improve_explanation": "generate",
    "build_inventory": "build", "build_outline": "build", "build_refs": "build",
    "build_section": "build", "build_integrate": "build", "build_fix": "build",
    "verify_notes": "verify",
    "extract_nodes": "generate", "judge_nodes": "verify", "verify_nodes": "verify",
    "adopt_stub": "generate", "node_question": "generate", "link_parents": "generate",
}
## @brief Tipos de trabajo del grafo de conocimiento (G3-G6).
NODE_JOB_TYPES = ("extract_nodes", "judge_nodes", "verify_nodes", "adopt_stub", "node_question", "link_parents")
## @brief Enumera los estados operativos de la cola.
# @details pending espera reclamación; claimed mantiene una reserva; done registra aceptación;
# failed conserva un fallo.
# @note Una reserva vencida permite reencolar; un resultado válido puede aceptarse tras vencer la
# reserva
# o tras un fallo si el trabajo no está invalidado.
JOB_STATUSES = ("pending", "claimed", "done", "failed")


## @brief Conserva una tarea de generación o auditoría y su estado de cola.
# @details Guarda entrada, contexto, prioridad, reclamaciones y vencimiento; curso y fragmento son
# opcionales.
# Los servicios validan el contenido del resultado y la vigencia del origen al aceptarlo.
class Job(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de trabajos.
    __tablename__ = "jobs"
    __table_args__ = (Index("uq_jobs_build_step_key", "build_id", "step", "step_key", unique=True,
                            sqlite_where=text("build_id IS NOT NULL")),)

    ## @brief Identifica el trabajo en heartbeat, release y entregas de resultados.
    # @details Es una clave primaria entera referenciada por artefactos y decisiones del juez.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Selecciona el contrato de entrada y resultado según JOB_TYPES.
    # @details Los servicios rechazan tipos desconocidos; la columna no declara un Enum SQL.
    type: Mapped[str] = mapped_column(String)
    ## @brief Vincula la tarea a un curso cuando lo tiene.
    # @details Es una referencia opcional a Course.id con ON DELETE CASCADE.
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=True
    )
    ## @brief Vincula la tarea a su fragmento de origen cuando corresponde.
    # @details Referencia DocumentChunk.id con ON DELETE SET NULL; los servicios comprueban por
    # separado su vigencia.
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Guarda la entrada y el contexto del contrato de trabajo como JSON.
    # @details El default dict crea un objeto por inserción; puede incluir versiones del origen para
    # validar el resultado.
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    ## @brief Guarda el estado operativo definido por JOB_STATUSES.
    # @details Empieza en pending y está indexado; done permite reconocer entregas repetidas.
    # @note La aceptación comprueba contenido e invalidación, sin exigir que siga claimed ni que la
    # reserva esté vigente.
    status: Mapped[str] = mapped_column(String, default="pending", index=True)
    ## @brief Ordena la atención de las tareas pendientes por prioridad descendente.
    # @details Es un entero indexado con default 0; la cola desempata por created_at ascendente.
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    ## @brief Registra el trabajador que reservó o entregó el trabajo.
    # @details Admite NULL; heartbeat y release exigen coincidencia con worker_id sobre una reserva
    # claimed.
    # La aceptación registra al trabajador que entrega el resultado sin exigir el propietario
    # anterior.
    claimed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    ## @brief Guarda el vencimiento UTC de la reserva temporal.
    # @details Es opcional e indexado; claim y heartbeat lo calculan con lease_minutes.
    # Al caducar, la recuperación reencola o falla según attempts y job_max_attempts; no bloquea por
    # sí sola un resultado válido.
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )
    ## @brief Cuenta las reclamaciones consumidas para limitar las recuperaciones por caducidad.
    # @details Empieza en cero; claim suma uno y release lo devuelve sin bajar de cero. heartbeat no
    # consume intentos.
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Conserva el diagnóstico de un fallo o invalidación de la tarea.
    # @details Admite NULL; la aceptación de un resultado válido lo limpia al marcar done.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Marca con una fecha UTC que el origen o la versión del trabajo ya no son válidos.
    # @details Admite NULL; una fecha impide aplicar el resultado. Un rechazo por contenido no
    # siempre invalida el trabajo.
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Perfil del Worker que debe atender el trabajo (generate, build o verify).
    profile: Mapped[str] = mapped_column(String, default="generate", server_default="generate", index=True)
    ## @brief El Core pide al Worker detener el trabajo; lo comunica la respuesta del heartbeat (N7).
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ## @brief Último progreso notificado por el heartbeat: fase, tokens generados y tokens/s.
    progress: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ## @brief Trabajo del que nace este (cadena generación → verificación → corrección).
    parent_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    build_id: Mapped[int | None] = mapped_column(ForeignKey("note_builds.id", ondelete="SET NULL"), nullable=True)
    step: Mapped[str | None] = mapped_column(String, nullable=True)
    step_key: Mapped[str | None] = mapped_column(String, nullable=True)


## @brief Decisión auditable del revisor (sustituye a judge_decisions).
# @details target_kind: question, note_section o flag. verdict: ok | bad (user_right solo en marcas).
class Verification(Base):
    __tablename__ = "verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_kind: Mapped[str] = mapped_column(String)
    target_id: Mapped[str] = mapped_column(String, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    heading_path: Mapped[str | None] = mapped_column(String, nullable=True)
    verdict: Mapped[str] = mapped_column(String)
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    dup_of: Mapped[str | None] = mapped_column(String, nullable=True)
    user_right: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reviewer: Mapped[str] = mapped_column(String, default="")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


VERIFY_CATEGORIES = ("wrong_answer", "ambiguous", "ungrounded", "bad_distractor", "bad_explanation", "duplicate")


## @brief Una fila por ejecución de un trabajo (N10): qué modelo y plantilla produjo cada resultado.
# @details El Worker rellena los metadatos en result y fail; un trabajo reintentado tiene varias filas.
class GenerationRun(Base):
    __tablename__ = "generation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String)
    profile: Mapped[str] = mapped_column(String, default="")
    backend: Mapped[str] = mapped_column(String, default="")
    model: Mapped[str] = mapped_column(String, default="")
    prompt_id: Mapped[str] = mapped_column(String, default="")
    prompt_version: Mapped[int] = mapped_column(Integer, default=0)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    input_hash: Mapped[str] = mapped_column(String, default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    outcome: Mapped[str] = mapped_column(String)  # ok | invalid | error | cancelled
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow)


## @brief Compuerta de la cola (N7): fila única con id=1.
# @details mode: paused, run_n (remaining trabajos), drain (hasta vaciar la cola) o window (franja horaria diaria).
class QueueControl(Base):
    __tablename__ = "queue_control"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String, default="paused")
    remaining: Mapped[int] = mapped_column(Integer, default=0)
    window_start: Mapped[str | None] = mapped_column(String, nullable=True)  # HH:MM local
    window_end: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


QUEUE_MODES = ("paused", "run_n", "drain", "window")


## @brief Diario compactado de una asignatura (D19).
class CourseJournal(Base):
    __tablename__ = "course_journal"

    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    content: Mapped[str] = mapped_column(Text, default="")
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


## @brief Una entrada de diario por resultado de trabajo; journal_compact las funde en CourseJournal.
class CourseJournalEntry(Base):
    __tablename__ = "course_journal_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    entry: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    compacted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


## @brief Modelo de embeddings con el que se calcularon los vectores actuales (C3).
# @details Fila única id=1. Cambiar de modelo invalida los vectores y reindex-embeddings los recalcula.
class EmbeddingState(Base):
    __tablename__ = "embedding_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model: Mapped[str] = mapped_column(String)
    dim: Mapped[int] = mapped_column(Integer)


class BackupRun(Base):
    __tablename__ = "backup_runs"
    __table_args__ = (
        CheckConstraint("kind IN ('db', 'questions', 'reviews')", name="backup_run_kind"),
        CheckConstraint("status IN ('ok', 'error')", name="backup_run_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    path: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


## @brief Marca de revisión enviada desde la app (N22): «creo que la respuesta es incorrecta».
# @details El UUID del cliente hace el alta idempotente. status: pending, accepted o rejected.
class QuestionFlag(Base):
    __tablename__ = "question_flags"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[str] = mapped_column(String, default="")
    flagged_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String, default="pending")
    ## wrong: pregunta o respuesta errónea (la oculta y pasa por el revisor); explanation: pide mejorar la explicación.
    kind: Mapped[str] = mapped_column(String, default="wrong", server_default="wrong")
    batch_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)


## @brief Estados del ciclo de vida de un nodo conceptual.
# @details candidate: extraído y pendiente de duplicados y verificación; active: verificado; stub: entidad
# conocida solo por referencia (sin claim); duplicate y rejected se conservan como registro; suspended: sin
# evidencia vigente.
NODE_STATUSES = ("candidate", "active", "stub", "duplicate", "rejected", "suspended")
## @brief Origen del contenido de un nodo: cita textual, deducido de sus hijos o conocimiento general.
NODE_PROVENANCE = ("text", "inferred", "external")
## @brief Forma del contenido del nodo; elige el prompt de la pregunta. `fact` es el dato puntual.
NODE_TYPES = ("definition", "property", "procedure", "comparison", "formula", "fact")
## @brief Tipos de arista: requires bloquea; related y contradicts son simétricas y no bloquean.
NODE_EDGE_TYPES = ("requires", "related", "contradicts")
## @brief Categorías de rechazo de la verificación de nodos.
NODE_VERIFY_CATEGORIES = ("unsupported", "not_self_contained", "multiple_ideas", "trivia", "wrong_type", "other")


## @brief Nodo conceptual del grafo de conocimiento: una idea atómica con nombre y afirmación.
# @details Un nodo tiene como máximo un artefacto por tipo (hoy, una pregunta MCQ). Que sea general o específico
# lo dice solo su posición en el grafo.
class Node(TimestampMixin, Base):
    __tablename__ = "nodes"
    __table_args__ = (
        CheckConstraint("status IN ('candidate', 'active', 'stub', 'duplicate', 'rejected', 'suspended')", name="node_status"),
        CheckConstraint("provenance IN ('text', 'inferred', 'external')", name="node_provenance"),
        Index("ix_nodes_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String)
    ## @brief Texto de hasta unas 5 líneas, autocontenido y con una sola idea; nulo en los stubs.
    claim: Mapped[str | None] = mapped_column(Text, nullable=True)
    semantic_type: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="candidate")
    provenance: Mapped[str] = mapped_column(String, default="text")
    duplicate_of: Mapped[str | None] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True)
    ## @brief Curso y fragmento de la evidencia primaria; de ellos hereda su pregunta.
    course_id: Mapped[int | None] = mapped_column(ForeignKey("courses.id", ondelete="SET NULL"), nullable=True, index=True)
    chunk_id: Mapped[int | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True, index=True)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Datos pendientes hasta la verificación: requires por nombre, veredictos del juez, intentos de adopción.
    draft: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    aliases: Mapped[list["NodeAlias"]] = relationship(cascade="all, delete-orphan")
    evidence: Mapped[list["NodeEvidence"]] = relationship(cascade="all, delete-orphan")
    subjects: Mapped[list["NodeSubject"]] = relationship(cascade="all, delete-orphan", foreign_keys="NodeSubject.node_id")


## @brief Nombres alternativos de un nodo; origin: extracted o learned (aprendido de un duplicado).
class NodeAlias(Base):
    __tablename__ = "node_aliases"
    __table_args__ = (UniqueConstraint("node_id", "alias"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String)
    origin: Mapped[str] = mapped_column(String, default="extracted")


## @brief Sujetos declarados por el extractor y el nodo al que se resolvieron.
class NodeSubject(Base):
    __tablename__ = "node_subjects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String)
    resolved_node_id: Mapped[str | None] = mapped_column(ForeignKey("nodes.id", ondelete="SET NULL"), nullable=True)


## @brief Cita literal que respalda un nodo, con su localizador. Exactamente uno de chunk_id/source_unit_id.
class NodeEvidence(Base):
    __tablename__ = "node_evidence"
    __table_args__ = (CheckConstraint("kind IN ('text', 'inferred', 'external')", name="node_evidence_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    chunk_id: Mapped[int | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True, index=True)
    source_unit_id: Mapped[int | None] = mapped_column(ForeignKey("source_units.id", ondelete="SET NULL"), nullable=True)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    locator: Mapped[str] = mapped_column(String, default="")
    kind: Mapped[str] = mapped_column(String, default="text")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


## @brief Arista entre nodos. related y contradicts son simétricas: se guardan una vez con parent_id < child_id.
class NodeEdge(Base):
    __tablename__ = "node_edges"
    __table_args__ = (CheckConstraint("type IN ('requires', 'related', 'contradicts')", name="node_edge_type"),
                      CheckConstraint("parent_id <> child_id", name="node_edge_distinct"))

    parent_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True)
    child_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True, index=True)
    type: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("generation_runs.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


## @brief Taxonomía y contexto de un nodo mediante las etiquetas existentes; no bloquea.
class NodeTag(Base):
    __tablename__ = "node_tags"

    node_id: Mapped[str] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
