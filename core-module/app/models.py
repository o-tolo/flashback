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
    String,
    Text,
    UniqueConstraint,
    CheckConstraint,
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


## @brief Enumera los tipos de material admitidos por los servicios.
# @details note identifica apuntes; exercise, ejercicios; exam, pruebas.
# Document.material_type usa este vocabulario sin una restricción Enum SQL.
MATERIAL_TYPES = ("note", "exercise", "exam")
## @brief Asocia cada tipo de material con su carpeta relativa al curso.
# @details Relaciona note con apuntes, exercise con ejercicios y exam con pruebas.
MATERIAL_SUBDIRS = {"note": "apuntes", "exercise": "ejercicios", "exam": "pruebas"}
## @brief Identifica la versión vigente del algoritmo de fragmentación.
# @details La ingesta la compara junto con el hash para decidir si reutiliza o recalcula los
# fragmentos.
# @note Document.chunker_version usa esta constante como default Python; su server_default histórico
# sigue en 1.
CHUNKER_VERSION = 2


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
    ## @brief Clasifica el material como note, exercise o exam.
    # @details Usa note por defecto y MATERIAL_SUBDIRS para ubicarlo; la columna no restringe los
    # valores en SQL.
    material_type: Mapped[str] = mapped_column(String, default="note")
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

    ## @brief Expone el documento de origen mediante la clave foránea document_id.
    # @details Es la inversa de Document.chunks, cuya colección controla el borrado de huérfanos.
    document: Mapped[Document] = relationship(back_populates="chunks")


## @brief Enumera los estados editoriales de una pregunta.
# @details active permite el repaso; suspended lo excluye; stale marca contenido desactualizado.
# Question.status usa este vocabulario sin un Enum SQL; CARD_STATES describe el aprendizaje.
QUESTION_STATUSES = ("active", "suspended", "stale")


## @brief Conserva una pregunta, su contenido y su procedencia editorial.
# @details Usa un UUID textual y referencias opcionales a fragmento y documento.
# QuestionState guarda por separado el estado de aprendizaje.
class Question(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de preguntas.
    __tablename__ = "questions"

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
# El replay lo reconstruye desde ReviewLog y, si existe, ReviewReplayBase.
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
    # @details Usa bitacora-fsrs-5-v1 como default Python y server_default; el replay comprueba su
    # compatibilidad.
    scheduler_version: Mapped[str] = mapped_column(String, default="bitacora-fsrs-5-v1",
                                                   server_default="bitacora-fsrs-5-v1")


## @brief Conserva el progreso heredado que los eventos disponibles no pueden reconstruir.
# @details Guarda una instantánea por pregunta; el replay solo aplica eventos con reviewed_at >
# through_at.
class ReviewReplayBase(Base):
    ## @brief Asigna el nombre SQL de la tabla de bases de reconstrucción heredadas.
    __tablename__ = "review_replay_bases"

    ## @brief Identifica la pregunta y limita a una base de progreso por pregunta.
    # @details Es clave primaria y foránea hacia Question.id con ON DELETE CASCADE.
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    ## @brief Guarda la instantánea serializable de CardState como JSON.
    # @details Conserva parámetros FSRS y contadores; due y last_review usan cadenas ISO o NULL,
    # que el replay recupera mediante datetime.fromisoformat.
    state: Mapped[dict] = mapped_column(JSON)
    ## @brief Fija el corte temporal UTC ya incluido en la instantánea.
    # @details El replay excluye los eventos con reviewed_at <= through_at.
    through_at: Mapped[datetime] = mapped_column(DateTime)
    ## @brief Guarda el motivo de conservar una base heredada.
    # @details legacy_state_not_reproducible indica que el historial no explica el progreso
    # existente.
    reason: Mapped[str] = mapped_column(String)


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


## @brief Conserva un resultado Markdown antes de publicarlo en disco.
# @details Guarda resúmenes y cuadernos con una única fila por course_id y relative_path.
# La revisión y el último trabajo aceptado detectan conflictos; las marcas de proyección permiten
# reintentar.
class GeneratedArtifact(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de artefactos Markdown.
    __tablename__ = "generated_artifacts"
    ## @brief Impide repetir la pareja course_id y relative_path.
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    ## @brief Identifica el artefacto con una clave primaria entera, independiente de su ruta y
    # revisión.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Vincula el artefacto a su curso y participa en la unicidad de la ruta.
    # @details Referencia Course.id con ON DELETE CASCADE.
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    ## @brief Vincula el artefacto a su documento de origen cuando corresponde.
    # @details Los resúmenes lo usan; el cuaderno global puede omitirlo.
    # Referencia Document.id con ON DELETE SET NULL para conservar el artefacto al borrar el
    # documento.
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    ## @brief Distingue summary para resúmenes y scratchpad para el cuaderno del curso.
    # @details El servicio aplica el contrato del trabajo; la columna no declara un Enum SQL.
    kind: Mapped[str] = mapped_column(String)
    ## @brief Guarda el destino de publicación relativo al directorio del curso.
    # @details Es único junto con course_id y normalmente queda bajo output; los servicios validan
    # la ruta.
    relative_path: Mapped[str] = mapped_column(String)
    ## @brief Guarda el Markdown completo aceptado como fuente de la proyección a disco.
    # @details El servicio valida el resultado y limita sus bytes UTF-8 con
    # Settings.max_artifact_bytes.
    content: Mapped[str] = mapped_column(Text)
    ## @brief Marca el artefacto pendiente de publicación o reparación en disco.
    # @details Empieza en True, con server_default 1, para publicar después de confirmar el
    # contenido en la base.
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    ## @brief Guarda el último diagnóstico de un fallo de publicación.
    # @details Admite NULL; content conserva el Markdown aceptado aunque falle la proyección.
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Versiona las sustituciones del contenido del artefacto.
    # @details Empieza en 1 como default Python y server_default; el servicio la incrementa al
    # sustituir el contenido.
    # Se compara con base_revision del trabajo para detectar resultados desactualizados.
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    ## @brief Identifica el último trabajo aceptado para detectar entregas desactualizadas.
    # @details Es una referencia opcional a Job.id con ON DELETE SET NULL.
    last_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)


## @brief Enumera los contratos de trabajo reconocidos por el núcleo.
# @details generate_chunk genera preguntas; judge_qa y judge_dedup auditan calidad y duplicidad;
# summarize_document crea resúmenes y update_scratchpad actualiza el cuaderno.
# Job.type usa estos nombres sin un Enum SQL.
JOB_TYPES = (
    "generate_chunk",
    "judge_qa",
    "judge_dedup",
    "summarize_document",
    "update_scratchpad",
)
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


## @brief Conserva una decisión reversible de calidad o duplicidad.
# @details Guarda veredicto, explicación, preguntas y trabajo de origen opcional.
# El estado editorial previo y las huellas de contenido permiten revisar o revertir sus efectos.
class JudgeDecision(TimestampMixin, Base):
    ## @brief Asigna el nombre SQL de la tabla de decisiones del juez.
    __tablename__ = "judge_decisions"

    ## @brief Identifica la decisión con una clave primaria entera para consultarla o revertirla.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Distingue qa para calidad y dedup para duplicidad.
    # @details Determina cómo interpretar el veredicto y la segunda pregunta, sin un Enum SQL.
    kind: Mapped[str] = mapped_column(String)
    ## @brief Identifica la pregunta principal evaluada mediante una clave foránea indexada.
    # @details Referencia Question.id con ON DELETE CASCADE.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    ## @brief Identifica la segunda pregunta de un juicio de duplicidad, si existe.
    # @details Referencia Question.id con ON DELETE SET NULL para conservar la decisión al borrar
    # esa pregunta.
    related_question_id: Mapped[str | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Guarda el resultado del juicio o del descarte automático.
    # @details Su significado depende de kind; los servicios suspenden la pregunta si el veredicto
    # lo exige.
    verdict: Mapped[str] = mapped_column(String)
    ## @brief Conserva la justificación textual de la decisión; por defecto, queda vacía.
    reasoning: Mapped[str] = mapped_column(Text, default="")
    ## @brief Vincula la decisión con el trabajo que la originó cuando existe.
    # @details Referencia Job.id con ON DELETE SET NULL para conservar la auditoría al borrar el
    # trabajo.
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Indica si ya se aplicó la reversión para evitar repetir sus efectos.
    # @details Empieza en False; revertir no garantiza reactivar la pregunta si quedan otras causas
    # de suspensión.
    reverted: Mapped[bool] = mapped_column(Boolean, default=False)
    ## @brief Conserva el estado editorial anterior que puede recuperarse al revertir.
    # @details Admite NULL; al encadenar decisiones negativas, los servicios propagan el estado
    # restaurable.
    previous_status: Mapped[str | None] = mapped_column(String, nullable=True)
    ## @brief Conserva si la suspensión anterior dependía de la fuente.
    # @details Es opcional y acompaña a previous_status; restaurarla exige comprobar el origen y las
    # demás decisiones.
    previous_source_suspended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ## @brief Registra el instante UTC de reversión; admite NULL mientras no haya fecha registrada.
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Identifica la versión evaluada del contenido de la pregunta principal.
    # @details Admite NULL y reserva 64 caracteres para SHA-256; las excepciones de duplicidad se
    # vinculan a esa versión.
    question_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ## @brief Identifica la versión evaluada del contenido de la pregunta relacionada.
    # @details Admite NULL y reserva 64 caracteres para SHA-256; junto con question_content_hash
    # identifica la pareja comparada.
    related_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
