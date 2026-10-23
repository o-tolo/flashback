## @file models.py
# @brief Define las entidades SQLAlchemy y los vocabularios persistentes del núcleo.
# @details Incluye organización de cursos, fuentes documentales, preguntas, aprendizaje, sincronización y
# trabajos.
# Las columnas DateTime siguen la convención de UTC sin tzinfo; la normalización de entradas corresponde a los
# servicios.
# @note Los defaults Python se aplican al persistir con SQLAlchemy; solo server_default declara un valor SQL.
# Las cascadas ON DELETE dependen de que las claves foráneas estén activas en la conexión de base de datos.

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


## @brief Obtiene el instante actual en UTC con el formato temporal del almacén.
# @details Consulta datetime.now(timezone.utc) y retira únicamente tzinfo para persistir el instante como
# DateTime sin zona.
# Se utiliza como callable de los valores por defecto y de actualización, para calcular la fecha cuando
# corresponde.
# @return datetime actual en UTC sin tzinfo, conservando la precisión de microsegundos disponible.
# @note Un valor sin tzinfo devuelto por esta función sigue representando UTC; no es la hora local del
# servidor.
def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


## @brief Proporciona la base declarativa común de los modelos SQLAlchemy.
# @details Las entidades persistidas heredan de DeclarativeBase a través de esta clase y comparten su
# metadata.
# No declara una tabla propia ni añade columnas; sirve al registro ORM y a la creación del esquema.
class Base(DeclarativeBase):
    pass


## @brief Añade marcas de creación y actualización a las entidades que lo heredan.
# @details Define columnas DateTime con valores Python calculados por utcnow en inserciones y actualizaciones
# ORM.
# El mixin no tiene tabla propia; cada modelo que lo usa persiste sus propias columnas temporales.
# @note Las fechas representan UTC sin tzinfo; los defaults no son triggers ni valores por defecto del
# servidor SQL.
class TimestampMixin:
    ## @brief Registra cuándo se insertó la entidad.
    # @details Columna DateTime no nula con default Python utcnow, evaluado durante la inserción si no se
    # aporta una fecha.
    # Representa UTC sin tzinfo y no equivale al momento de una acción histórica importada por un cliente.
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ## @brief Registra la última modificación cubierta por el ORM.
    # @details Columna DateTime no nula, inicializada con utcnow y actualizada mediante onupdate=utcnow.
    # El mecanismo Python no garantiza actualizar la marca en escrituras SQL directas ni al modificar otras
    # tablas.
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


## @brief Agrupa cursos para repartir las preguntas del plan diario.
# @details Persiste nombre único, peso relativo y activación en review_groups, junto con las marcas
# TimestampMixin.
# El esquema exige peso positivo y utiliza AUTOINCREMENT de SQLite para no reutilizar identificadores
# eliminados.
class ReviewGroup(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de grupos de repaso.
    # @details El nombre review_groups es el destino de la clave foránea Course.review_group_id.
    # Forma parte del esquema SQL y de las consultas de planificación y sincronización.
    __tablename__ = "review_groups"
    ## @brief Declara las restricciones y opciones de la tabla de grupos.
    # @details positive_group_weight exige weight > 0 en la base de datos.
    # sqlite_autoincrement=True evita reutilizar claves enteras previamente asignadas en SQLite.
    __table_args__ = (CheckConstraint("weight > 0", name="positive_group_weight"), {"sqlite_autoincrement": True})

    ## @brief Identifica de forma estable un grupo de repaso.
    # @details Clave primaria entera autoincremental referenciada por Course.review_group_id.
    # La inicialización reserva el grupo General con id=1; SQLite no reutiliza los identificadores borrados de
    # esta tabla.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ## @brief Guarda el nombre de presentación del grupo.
    # @details Cadena no nula y única en review_groups; identifica el grupo para su selección y
    # administración.
    # La unicidad la aplica el esquema, pero esta columna no impone un mínimo de caracteres.
    name: Mapped[str] = mapped_column(String, unique=True)
    ## @brief Pondera la participación del grupo en el plan diario.
    # @details Float sin unidades, inicialmente 1.0, sujeto a la restricción SQL weight > 0.
    # El planificador utiliza pesos relativos entre grupos; no representa un cupo fijo de preguntas.
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    ## @brief Controla la participación del grupo en la planificación automática.
    # @details Booleano no nulo con default Python True. Desactivarlo excluye sus cursos del plan automático.
    # La selección manual explícita puede incluir grupos deshabilitados, sin cambiar el indicador persistido.
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


## @brief Representa un curso y su organización para el estudio.
# @details Persiste identidad, textos descriptivos y pertenencia a un grupo de repaso en courses.
# El slug único enlaza la API con el directorio del curso; las etiquetas añaden clasificación de muchos a
# muchos.
class Course(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de cursos.
    # @details El nombre courses es referenciado por documentos, preguntas, trabajos, artefactos y vínculos de
    # etiquetas.
    # Estas referencias permiten aplicar la política de borrado declarada por cada modelo dependiente.
    __tablename__ = "courses"

    ## @brief Identifica internamente el curso.
    # @details Clave primaria entera utilizada por las claves foráneas de materiales, preguntas y trabajos.
    # Es independiente del slug público y de los textos de presentación.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica el curso en rutas de la API y del almacenamiento.
    # @details Cadena no nula, única e indexada; determina el directorio del curso bajo courses.
    # La validación de segmentos seguros para rutas corresponde a los servicios, no al tipo String de esta
    # columna.
    slug: Mapped[str] = mapped_column(String, unique=True, index=True)
    ## @brief Guarda el nombre visible del curso.
    # @details Cadena no nula usada para presentación; el esquema no exige que sea única.
    # La identidad técnica del curso se conserva en id y slug.
    name: Mapped[str] = mapped_column(String)
    ## @brief Guarda la descripción libre del curso.
    # @details Columna Text no nula con default Python de cadena vacía.
    # Aporta contexto descriptivo sin intervenir en las claves de almacenamiento o de planificación.
    description: Mapped[str] = mapped_column(Text, default="")
    ## @brief Asocia el curso a su único grupo de planificación.
    # @details Clave foránea no nula hacia ReviewGroup.id, con default Python 1.
    # La inicialización crea General con ese identificador; el grupo determina el peso y la elegibilidad
    # automática.
    review_group_id: Mapped[int] = mapped_column(ForeignKey("review_groups.id"), default=1)

    ## @brief Expone las etiquetas que clasifican el curso.
    # @details Colección ORM de Tag a través de la tabla secundaria course_tags, sincronizada con Tag.courses.
    # Los vínculos se persisten en CourseTag y son independientes de la pertenencia al grupo de repaso.
    tags: Mapped[list["Tag"]] = relationship(
        secondary="course_tags", back_populates="courses"
    )


## @brief Representa una etiqueta compartida entre cursos.
# @details Persiste un nombre único y las marcas TimestampMixin en tags.
# Su colección de cursos se resuelve mediante CourseTag; la etiqueta no define cuotas de planificación.
class Tag(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de etiquetas.
    # @details El nombre tags es el destino de CourseTag.tag_id.
    # La asociación con los cursos se almacena por separado en course_tags.
    __tablename__ = "tags"

    ## @brief Identifica internamente una etiqueta.
    # @details Clave primaria entera referenciada por los vínculos CourseTag.
    # Permite asociar una misma etiqueta a varios cursos sin duplicar su registro.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Guarda el nombre único de la etiqueta.
    # @details Cadena no nula con restricción de unicidad en la base de datos.
    # El esquema no establece un catálogo cerrado ni un mínimo de caracteres para este nombre.
    name: Mapped[str] = mapped_column(String, unique=True)

    ## @brief Expone los cursos que comparten esta etiqueta.
    # @details Colección ORM de Course mediante course_tags, inversa de Course.tags.
    # Modificar la asociación afecta a los vínculos, sin convertir la etiqueta en un grupo de repaso.
    courses: Mapped[list[Course]] = relationship(
        secondary="course_tags", back_populates="tags"
    )


## @brief Persiste la asociación de muchos a muchos entre cursos y etiquetas.
# @details La clave primaria compuesta impide repetir la pareja course_id y tag_id.
# Cada clave foránea declara ON DELETE CASCADE para retirar el vínculo si se borra uno de sus extremos.
# @note La cascada del vínculo no elimina el curso ni la etiqueta del otro extremo.
class CourseTag(Base):
    ## @brief Identifica la tabla de vínculos entre cursos y etiquetas.
    # @details El nombre course_tags se usa como secondary en Course.tags y Tag.courses.
    # Almacena únicamente las dos referencias que forman la asociación.
    __tablename__ = "course_tags"

    ## @brief Identifica el curso de la asociación.
    # @details Clave foránea hacia Course.id y parte de la clave primaria compuesta.
    # El borrado físico del curso elimina este vínculo mediante ON DELETE CASCADE.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    ## @brief Identifica la etiqueta de la asociación.
    # @details Clave foránea hacia Tag.id y parte de la clave primaria compuesta.
    # El borrado físico de la etiqueta elimina este vínculo mediante ON DELETE CASCADE.
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True
    )


## @brief Enumera los tipos de material reconocidos por los servicios.
# @details Tupla con note, exercise y exam para distinguir apuntes, ejercicios y pruebas.
# Proporciona el vocabulario de Document.material_type; la columna SQL no declara una restricción Enum.
MATERIAL_TYPES = ("note", "exercise", "exam")
## @brief Relaciona cada tipo de material con su carpeta de entrada.
# @details Asocia note con apuntes, exercise con ejercicios y exam con pruebas, como nombres relativos al
# curso.
# Complementa MATERIAL_TYPES para ubicar y clasificar los materiales durante la ingesta.
MATERIAL_SUBDIRS = {"note": "apuntes", "exercise": "ejercicios", "exam": "pruebas"}
## @brief Identifica la versión vigente del algoritmo de fragmentación.
# @details Entero actualmente igual a 2, persistido al ingerir un documento.
# La ingesta compara contenido y versión para decidir si reutiliza el troceado o lo recalcula.
# @note El default Python de Document.chunker_version usa esta constante; su server_default histórico sigue
# siendo 1.
CHUNKER_VERSION = 2


## @brief Representa un material de origen dentro de un curso.
# @details Identifica el material por la pareja única course_id y relative_path y conserva hash, idioma y
# versión de troceado.
# Gestiona baja lógica y estado de proyección; sus fragmentos permiten conservar la procedencia histórica de
# preguntas.
class Document(TimestampMixin, Base):
    ## @brief Identifica la tabla de materiales de origen.
    # @details El nombre documents es el destino de referencias de fragmentos, preguntas y artefactos.
    # Sus registros describen el origen; el Markdown fragmentado se conserva en document_chunks.
    __tablename__ = "documents"
    ## @brief Impide duplicar una ruta documental dentro del mismo curso.
    # @details La restricción UniqueConstraint abarca course_id y relative_path.
    # Cursos distintos pueden registrar la misma ruta relativa sin conflicto.
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    ## @brief Identifica el documento en el almacén.
    # @details Clave primaria entera referenciada por fragmentos, preguntas y artefactos.
    # La baja lógica conserva este identificador y sus vínculos para poder restaurar el origen.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica el curso propietario del documento.
    # @details Clave foránea no nula e indexada hacia Course.id.
    # ON DELETE CASCADE elimina el documento si el curso se borra físicamente.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    ## @brief Guarda la ubicación del material relativa al directorio del curso.
    # @details Cadena no nula que participa en la unicidad con course_id.
    # Los servicios validan la seguridad y pertenencia de la ruta antes de acceder al disco; String no realiza
    # esa validación.
    relative_path: Mapped[str] = mapped_column(String)
    ## @brief Clasifica el origen como apunte, ejercicio o prueba.
    # @details Cadena no nula con default Python note y vocabulario MATERIAL_TYPES.
    # MATERIAL_SUBDIRS relaciona ese tipo con su carpeta de entrada; no se declara una restricción SQL de
    # valores admitidos.
    material_type: Mapped[str] = mapped_column(String, default="note")
    ## @brief Guarda el idioma utilizado como contexto de generación.
    # @details Columna String(2) no nula con default Python es, destinada a códigos de idioma de dos
    # caracteres.
    # La declaración de longitud no valida por sí sola que el contenido sea un código de idioma reconocido.
    language: Mapped[str] = mapped_column(String(2), default="es")
    ## @brief Identifica la versión del Markdown completo del documento.
    # @details Cadena de 64 caracteres destinada al SHA-256 hexadecimal del texto íntegro codificado en UTF-8.
    # La ingesta detecta cambios sin consultar la fecha del archivo y no aplica aquí hash_normalized.
    content_hash: Mapped[str] = mapped_column(String(64))
    ## @brief Marca la baja lógica del material de origen.
    # @details DateTime UTC sin tzinfo y nullable; NULL indica que el documento no está dado de baja.
    # La retirada conserva el registro y su procedencia; la reaparición del material puede limpiar la marca.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Señala que debe regenerarse la proyección de preguntas en disco.
    # @details Booleano no nulo con default Python False y server_default 0.
    # La marca permite reintentar la publicación tras confirmar cambios; el contenido vigente permanece en la
    # base de datos.
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ## @brief Conserva el diagnóstico de un fallo de proyección documental.
    # @details Columna Text nullable utilizada para inspeccionar y reparar escrituras de preguntas en disco.
    # Es metadato de publicación y no sustituye el contenido ni el historial persistidos.
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Guarda la versión del algoritmo que produjo los fragmentos.
    # @details Entero no nulo con default Python CHUNKER_VERSION y server_default histórico 1.
    # Una diferencia respecto a la versión vigente obliga a reconsiderar el troceado aunque content_hash
    # coincida.
    chunker_version: Mapped[int] = mapped_column(Integer, default=CHUNKER_VERSION, server_default="1")

    ## @brief Permite acceder al curso propietario mediante el ORM.
    # @details Relación escalar de Course inferida a partir de Document.course_id.
    # No añade una columna ni sustituye la clave foránea que persiste la pertenencia.
    course: Mapped[Course] = relationship()
    ## @brief Expone los fragmentos vigentes e históricos del documento.
    # @details Colección ORM inversa de DocumentChunk.document, ordenada por ordinal; retired_at distingue los
    # fragmentos retirados.
    # La cascada all, delete-orphan elimina físicamente un fragmento retirado de esta colección.
    # @note La ingesta conserva los fragmentos históricos en la colección y utiliza una retirada lógica para
    # mantener procedencia.
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan",
        order_by="DocumentChunk.ordinal",
    )


## @brief Representa una unidad documental de procedencia, vectorización y generación.
# @details Persiste el Markdown, la jerarquía de encabezados y su hash en document_chunks.
# La pareja documento y ordinal es única; la retirada lógica conserva versiones históricas y sus referencias.
class DocumentChunk(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de fragmentos.
    # @details El nombre document_chunks es el destino de Question.chunk_id y Job.chunk_id.
    # Cada registro conserva su contenido fuente aunque deje de formar parte del documento vigente.
    __tablename__ = "document_chunks"
    ## @brief Impide repetir un ordinal dentro del mismo documento.
    # @details UniqueConstraint combina document_id y ordinal; no exige que el ordinal sea positivo.
    # La ingesta usa ordinales negativos temporales e históricos para respetar esta unicidad al reordenar.
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    ## @brief Identifica de forma persistente el fragmento de origen.
    # @details Clave primaria entera utilizada por preguntas, trabajos y el índice vectorial.
    # La ingesta puede reutilizarla al reconocer el mismo contenido y la conserva en la retirada lógica.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Asocia el fragmento a su documento.
    # @details Clave foránea no nula e indexada hacia Document.id.
    # ON DELETE CASCADE elimina físicamente el fragmento si desaparece su documento del almacén.
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ## @brief Ordena el fragmento dentro de su documento.
    # @details Entero sin unidades, único junto con document_id; los fragmentos vigentes se numeran desde
    # cero.
    # Los retirados usan -id y la reordenación reserva una banda negativa temporal para evitar colisiones.
    ordinal: Mapped[int] = mapped_column(Integer)
    ## @brief Conserva la jerarquía temática de encabezados del fragmento.
    # @details Cadena no nula con default Python vacío; la ingesta separa los niveles mediante « > ».
    # Añade contexto a la generación sin sustituir al Markdown guardado en content.
    heading_path: Mapped[str] = mapped_column(String, default="")
    ## @brief Conserva el Markdown fuente del fragmento.
    # @details Columna Text no nula que alimenta la generación de preguntas y la vectorización.
    # La retirada lógica mantiene este texto para explicar la procedencia de contenido histórico.
    content: Mapped[str] = mapped_column(Text)
    ## @brief Identifica el contenido reutilizable del fragmento.
    # @details Cadena de 64 caracteres destinada al SHA-256 hexadecimal, calculado con normalización si
    # hash_normalized está activo.
    # La ingesta empareja ocurrencias del mismo hash; este campo no tiene restricción de unicidad.
    content_hash: Mapped[str] = mapped_column(String(64))
    ## @brief Registra la vectorización del fragmento.
    # @details DateTime UTC sin tzinfo y nullable; NULL permite detectar contenido que necesita insertar o
    # actualizar su vector.
    # El vector se almacena en el índice específico, no en esta columna temporal.
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Marca cuándo dejó de estar vigente el fragmento.
    # @details DateTime UTC sin tzinfo y nullable; NULL identifica los fragmentos actuales del documento.
    # Una fecha conserva la procedencia histórica y permite invalidar tareas o suspender preguntas asociadas.
    retired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    ## @brief Expone el documento de origen del fragmento.
    # @details Relación escalar ORM a través de document_id, inversa de Document.chunks.
    # La pertenencia se persiste en la clave foránea y la colección del documento controla el borrado de
    # huérfanos.
    document: Mapped[Document] = relationship(back_populates="chunks")


## @brief Enumera los estados editoriales reconocidos de una pregunta.
# @details active permite el repaso, suspended excluye la pregunta del plan y stale identifica contenido
# desactualizado.
# Este vocabulario es independiente de CARD_STATES; Question.status es String y no declara un Enum SQL.
QUESTION_STATUSES = ("active", "suspended", "stale")


## @brief Persiste una pregunta y su procedencia editorial.
# @details Identifica el contenido con un UUID textual y guarda formato, payload y estado en questions.
# Las referencias opcionales a fragmento y documento conservan la trazabilidad; QuestionState gestiona el
# aprendizaje.
class Question(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de preguntas.
    # @details El nombre questions es el destino de las referencias de estado de aprendizaje, repasos y
    # decisiones del juez.
    # Su clave primaria textual también identifica las preguntas en las proyecciones a disco y en los
    # clientes.
    __tablename__ = "questions"

    ## @brief Identifica globalmente la pregunta mediante un UUID textual.
    # @details Clave primaria String(36) con default Python que genera uuid4 y lo convierte a texto en cada
    # inserción.
    # Se comparte con el estado de aprendizaje y las referencias históricas; permite identificar el contenido
    # proyectado.
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    ## @brief Asocia la pregunta al curso propietario.
    # @details Clave foránea no nula e indexada hacia Course.id.
    # ON DELETE CASCADE elimina las preguntas del curso y activa las cascadas de sus registros dependientes.
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    ## @brief Conserva la procedencia concreta de la pregunta en un fragmento.
    # @details Clave foránea nullable hacia DocumentChunk.id; admite preguntas sin fragmento, como las creadas
    # manualmente.
    # ON DELETE SET NULL conserva la pregunta y sus repasos si el fragmento se elimina físicamente.
    # @note Retirar lógicamente un fragmento conserva la referencia; SET NULL depende del borrado físico del
    # fragmento.
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Conserva la procedencia documental aunque no haya fragmento concreto.
    # @details Clave foránea nullable e indexada hacia Document.id.
    # ON DELETE SET NULL permite mantener la pregunta cuando desaparece físicamente el documento asociado.
    source_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    ## @brief Distingue la suspensión causada por un origen no vigente.
    # @details Booleano no nulo con default Python False y server_default 0.
    # La ingesta lo usa para reconocer preguntas restaurables al reaparecer su fuente, sin confundirlas con
    # suspensiones manuales o del juez.
    source_suspended: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    ## @brief Identifica el formato del contenido de la pregunta.
    # @details Cadena no nula con default Python mcq; la planificación actual admite ese formato de opción
    # múltiple.
    # El esquema no limita la columna a mcq; los servicios deciden qué formatos pueden validarse y repasarse.
    type: Mapped[str] = mapped_column(String, default="mcq")
    ## @brief Persiste el contenido estructurado de la pregunta.
    # @details JSON no nulo; el contrato MCQ usa statement, answer y distractors, con explanation como texto
    # opcional.
    # Los servicios exigen enunciado y opciones no vacíos, opciones distintas y suficientes distractores; JSON
    # no impone ese contrato.
    payload: Mapped[dict] = mapped_column(JSON)
    ## @brief Guarda el estado editorial de la pregunta.
    # @details Cadena no nula e indexada con default Python active y vocabulario QUESTION_STATUSES.
    # La planificación requiere active, además de contenido y estado de aprendizaje válidos; no basta con que
    # la pregunta exista.
    status: Mapped[str] = mapped_column(String, default="active", index=True)
    ## @brief Registra cuándo se vectorizó el enunciado de la pregunta.
    # @details DateTime UTC sin tzinfo y nullable; NULL permite localizar preguntas con vectorización
    # pendiente.
    # La marca acompaña al vector del índice específico y facilita los reintentos cuando el servicio remoto
    # falla.
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    ## @brief Expone el estado de aprendizaje asociado a la pregunta.
    # @details Relación ORM escalar inversa de QuestionState.question; la clave primaria compartida limita a
    # una fila por pregunta.
    # La cascada all, delete-orphan elimina el estado con la pregunta o al desvincularlo.
    # @note La relación no crea automáticamente QuestionState; la planificación necesita una fila de estado
    # válida.
    state: Mapped["QuestionState"] = relationship(
        back_populates="question", cascade="all, delete-orphan", uselist=False
    )


## @brief Enumera las fases de aprendizaje utilizadas por FSRS.
# @details new representa una pregunta sin estrenar; learning, review y relearning describen aprendizaje,
# repaso y reaprendizaje.
# Es el vocabulario de QuestionState.state y CardState, distinto del estado editorial de Question.
CARD_STATES = ("new", "learning", "review", "relearning")


## @brief Persiste el resumen mutable de aprendizaje de una pregunta.
# @details La clave primaria es también referencia a Question.id, por lo que existe como máximo una fila por
# pregunta.
# Guarda parámetros FSRS, contadores y fechas; el replay reproduce ReviewLog y, si existe, parte de
# ReviewReplayBase.
# @note Los rangos y la coherencia del estado se comprueban en los servicios; estas columnas no declaran
# CheckConstraint.
class QuestionState(Base):
    ## @brief Identifica la tabla persistente del estado de aprendizaje.
    # @details El nombre question_states se usa para unir preguntas con sus parámetros FSRS.
    # Una actualización sustituye el resumen de progreso sin reemplazar los eventos históricos de review_logs.
    __tablename__ = "question_states"

    ## @brief Comparte la identidad del estado con la pregunta.
    # @details Clave primaria y foránea hacia Question.id, con ON DELETE CASCADE.
    # Impide dos filas de estado para la misma pregunta y elimina el estado si aquella se borra físicamente.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    ## @brief Guarda la estabilidad de memoria estimada por FSRS.
    # @details Float expresado en días, con default Python 0.0 para una pregunta todavía sin inicializar.
    # El planificador lo utiliza para estimar retención e intervalo; no es una duración de respuesta ni un
    # porcentaje.
    stability: Mapped[float] = mapped_column(Float, default=0.0)
    ## @brief Guarda la dificultad de aprendizaje estimada por FSRS.
    # @details Float sin unidades con default Python 0.0; ese cero representa el estado inicial de una
    # pregunta nueva.
    # Las fórmulas de inicialización y actualización de FSRSScheduler acotan el resultado al intervalo de 1 a
    # 10.
    # @note La columna no impone ese intervalo en SQL ni representa una valoración de respuesta de la escala 1
    # a 4.
    difficulty: Mapped[float] = mapped_column(Float, default=0.0)
    ## @brief Registra el próximo vencimiento de repaso.
    # @details DateTime UTC sin tzinfo, nullable e indexado para localizar preguntas vencidas.
    # Puede ser NULL en una pregunta nueva; el plan exige vencimiento definido y no futuro en una pregunta ya
    # repasada.
    due: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    ## @brief Guarda la fase de aprendizaje actual.
    # @details Cadena no nula con default Python new y vocabulario CARD_STATES.
    # Un estado nuevo coherente tiene reps igual a cero y last_review ausente; los servicios validan estas
    # relaciones.
    state: Mapped[str] = mapped_column(String, default="new")
    ## @brief Cuenta los repasos aplicados al estado de aprendizaje.
    # @details Entero con default Python 0; cada transición de FSRSScheduler.schedule suma uno, incluido un
    # fallo.
    # La reconstrucción histórica recalcula el total a partir de los eventos y de la posible base heredada.
    reps: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Cuenta las valoraciones again aplicadas por el planificador.
    # @details Entero con default Python 0, incrementado por cada fallo, incluso durante aprendizaje o
    # reaprendizaje.
    # No se limita a los olvidos de preguntas que ya estaban en la fase review.
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Conserva el instante del último repaso aplicado.
    # @details DateTime UTC sin tzinfo y nullable; NULL representa ausencia de repaso en una pregunta nueva.
    # FSRS mide desde aquí los días transcurridos; se utiliza el instante de respuesta y no el de recepción
    # del servidor.
    last_review: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    ## @brief Expone la pregunta a la que pertenece este estado.
    # @details Relación escalar ORM basada en question_id, inversa de Question.state.
    # El vínculo comparte la clave primaria de la pregunta y no añade una identidad independiente.
    question: Mapped[Question] = relationship(back_populates="state")


## @brief Enumera las valoraciones de respuesta que se registran en los repasos.
# @details again corresponde a fallo; hard, good y easy corresponden a aciertos clasificados por tiempo de
# respuesta.
# Los servicios usan los umbrales FSRS de Settings para calcularlas; ReviewLog.rating conserva el nombre
# textual.
RATINGS = ("again", "hard", "good", "easy")
## @brief Traduce las valoraciones textuales a la escala numérica del planificador.
# @details Asocia again=1, hard=2, good=3 y easy=4.
# La reconstrucción histórica utiliza esta correspondencia para aplicar las mismas valoraciones persistidas.
RATING_VALUES = {"again": 1, "hard": 2, "good": 3, "easy": 4}


## @brief Conserva un evento de repaso para auditoría y reconstrucción del progreso.
# @details El UUID del cliente aporta idempotencia a reintentos offline; rating y scheduler_version permiten
# reproducir el efecto.
# Distingue el instante de respuesta del de recepción, de modo que el replay puede respetar la cronología del
# estudio.
class ReviewLog(Base):
    ## @brief Identifica la tabla persistente de eventos de repaso.
    # @details El nombre review_logs es utilizado por reconstrucción, estadísticas y cómputo de cuotas
    # diarias.
    # Sus registros conservan las respuestas recibidas, mientras QuestionState mantiene su resumen mutable.
    __tablename__ = "review_logs"

    ## @brief Identifica el evento mediante el UUID enviado por el cliente.
    # @details Clave primaria String(36) sin generador por defecto en el modelo.
    # Los servicios reutilizan este identificador para evitar aplicar otra vez un evento reenviado desde un
    # cliente offline.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ## @brief Asocia el evento a la pregunta repasada.
    # @details Clave foránea no nula e indexada hacia Question.id.
    # ON DELETE CASCADE elimina también los eventos históricos si la pregunta se borra físicamente.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    ## @brief Conserva la valoración aplicada al planificador.
    # @details Cadena no nula del vocabulario RATINGS, calculada a partir del acierto y el tiempo de
    # respuesta.
    # El replay utiliza el valor persistido y RATING_VALUES, sin recalcularlo con umbrales posteriores.
    rating: Mapped[str] = mapped_column(String)
    ## @brief Registra si la respuesta del cliente fue correcta.
    # @details Booleano no nulo conservado para auditoría y estadísticas.
    # Acompaña a rating, que además refleja la clasificación temporal de los aciertos.
    correct: Mapped[bool] = mapped_column(Boolean)
    ## @brief Guarda la duración de la respuesta.
    # @details Entero expresado en milisegundos, comparable con Settings.fsrs_fast_ms y Settings.fsrs_slow_ms.
    # La validación de entrada corresponde a los servicios; esta columna no declara una restricción SQL de no
    # negatividad.
    elapsed_ms: Mapped[int] = mapped_column(Integer)
    ## @brief Registra cuándo respondió el cliente.
    # @details DateTime no nulo normalizado por los servicios a UTC sin tzinfo antes de persistir.
    # Ordena la reconstrucción cronológica y determina el día local de cuotas y estadísticas, aunque el envío
    # sea posterior.
    reviewed_at: Mapped[datetime] = mapped_column(DateTime)
    ## @brief Registra cuándo recibió el servidor el evento.
    # @details DateTime no nulo con default Python utcnow, expresado en UTC sin tzinfo.
    # Puede ser posterior a reviewed_at por desconexión del cliente y permite analizar el orden de llegada
    # histórico.
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ## @brief Identifica las reglas de planificación usadas al registrar el repaso.
    # @details Cadena no nula con default Python y server_default bitacora-fsrs-5-v1.
    # La reconstrucción comprueba su compatibilidad para evitar reproducir eventos con reglas distintas sin
    # advertirlo.
    scheduler_version: Mapped[str] = mapped_column(String, default="bitacora-fsrs-5-v1",
                                                   server_default="bitacora-fsrs-5-v1")


## @brief Preserva progreso heredado que los eventos disponibles no pueden reconstruir.
# @details Guarda una instantánea por pregunta y un corte temporal para continuar el replay sin inventar
# repasos ausentes.
# Solo los eventos con reviewed_at estrictamente posterior al corte se aplican sobre la base.
class ReviewReplayBase(Base):
    ## @brief Identifica la tabla de bases de reconstrucción heredadas.
    # @details El nombre review_replay_bases se consulta antes de reproducir el historial de una pregunta.
    # Su presencia permite conservar un estado inicial distinto de CardState nuevo.
    __tablename__ = "review_replay_bases"

    ## @brief Identifica la pregunta cuya base de progreso se conserva.
    # @details Clave primaria y foránea hacia Question.id, con ON DELETE CASCADE.
    # Limita a una instantánea base por pregunta y la elimina cuando esta se borra físicamente.
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    ## @brief Persiste la instantánea serializable de CardState.
    # @details JSON no nulo que conserva los parámetros FSRS y contadores del estado heredado.
    # due y last_review se convierten a cadenas ISO o NULL; el replay los deserializa mediante
    # datetime.fromisoformat.
    state: Mapped[dict] = mapped_column(JSON)
    ## @brief Delimita la historia ya absorbida por la instantánea.
    # @details DateTime UTC sin tzinfo y no nulo, utilizado como corte inclusivo de la base.
    # El replay excluye los eventos con reviewed_at menor o igual y aplica únicamente los estrictamente
    # posteriores.
    through_at: Mapped[datetime] = mapped_column(DateTime)
    ## @brief Explica por qué fue necesaria una base heredada.
    # @details Cadena no nula de diagnóstico; el servicio utiliza legacy_state_not_reproducible cuando el
    # historial no explica el progreso.
    # Conserva el motivo sin añadir eventos artificiales ni modificar la identidad de la pregunta.
    reason: Mapped[str] = mapped_column(String)


## @brief Conserva la identidad y los secretos del almacén de sincronización.
# @details La inicialización mantiene una fila compartida con id=1 para la época y la firma de cursores.
# Estos metadatos permiten rechazar cursores de otra base y detectar alteraciones en su contenido.
# @note El esquema no impide crear otras filas; la unicidad funcional de id=1 corresponde a la inicialización.
class SyncMeta(Base):
    ## @brief Identifica la tabla de metadatos de sincronización.
    # @details El nombre sync_meta se utiliza para recuperar la época del almacén y la clave de firma de
    # cursores.
    # No contiene contenido académico ni forma parte de las entidades publicadas al cliente.
    __tablename__ = "sync_meta"
    ## @brief Identifica la fila de metadatos del almacén.
    # @details Clave primaria entera; la inicialización y los servicios utilizan el valor 1 como registro
    # compartido.
    # La columna no declara un valor por defecto ni una restricción que obligue a usar ese número.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica la época del almacén a la que pertenecen los cursores.
    # @details Cadena no nula incluida en el contrato de sincronización.
    # Permite detectar un cursor emitido por otra base o por una época distinta y exigir una nueva descarga
    # inicial.
    epoch: Mapped[str] = mapped_column(String)
    ## @brief Guarda la clave privada de firma de los cursores.
    # @details Cadena no nula utilizada por HMAC-SHA256 para verificar integridad.
    # Es metadato interno del servidor y no se incorpora a las proyecciones públicas de entidades.
    secret: Mapped[str] = mapped_column(String)


## @brief Persiste el registro incremental de cambios para clientes.
# @details Cada secuencia identifica una versión histórica de una entidad, con operación y payload opcional.
# SQLite AUTOINCREMENT evita reutilizar secuencias que ya hayan formado parte de un cursor de sincronización.
class SyncChange(Base):
    ## @brief Identifica la tabla persistente del registro de cambios.
    # @details El nombre sync_changes se utiliza para descargar incrementos ordenados por seq.
    # Conserva versiones históricas que pueden proyectarse como contenido o como bajas para los clientes.
    __tablename__ = "sync_changes"
    ## @brief Evita reutilizar secuencias del registro incremental en SQLite.
    # @details sqlite_autoincrement=True aplica AUTOINCREMENT a la clave primaria entera seq.
    # Protege la continuidad de los cursores frente a la reutilización de identificadores borrados.
    __table_args__ = {"sqlite_autoincrement": True}
    ## @brief Ordena globalmente los cambios dentro de la época del almacén.
    # @details Clave primaria entera autoincremental utilizada como posición de cursor y revisión publicada.
    # No representa una fecha ni un contador independiente por entidad, y no garantiza secuencias sin huecos.
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ## @brief Identifica el tipo de entidad afectada por el cambio.
    # @details Cadena no nula que, junto con entity_id, permite localizar la entidad en el cliente.
    # El servicio de sincronización interpreta el tipo para proyectar y validar el payload histórico.
    entity: Mapped[str] = mapped_column(String)
    ## @brief Guarda el identificador textual de la entidad afectada.
    # @details Cadena no nula que acompaña al discriminador entity.
    # No declara una clave foránea, para poder conservar cambios y bajas de entidades que ya no existen.
    entity_id: Mapped[str] = mapped_column(String)
    ## @brief Indica si el cambio publica contenido o elimina una entidad.
    # @details Cadena no nula interpretada por el servicio de sincronización; delete se proyecta como una
    # baja.
    # La operación se conserva junto a la versión histórica y no modifica por sí sola la tabla de origen.
    operation: Mapped[str] = mapped_column(String)
    ## @brief Conserva los datos de la entidad en la versión del cambio.
    # @details Columna JSON nullable; NULL permite representar una baja sin contenido.
    # El servicio proyecta esta instantánea histórica y puede convertir una pregunta no repasable en una baja
    # para el cliente.
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)


## @brief Conserva un resultado Markdown generado antes de proyectarlo a disco.
# @details Persiste resúmenes documentales y el cuaderno del curso, con una única fila por pareja curso y ruta
# relativa.
# La revisión y el último trabajo aceptado permiten detectar conflictos; las marcas de proyección facilitan
# reintentar la publicación.
class GeneratedArtifact(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de artefactos Markdown.
    # @details El nombre generated_artifacts contiene el contenido confirmado y sus metadatos de versión y
    # publicación.
    # La proyección a archivos se deriva de estas filas y puede repararse si falla la escritura.
    __tablename__ = "generated_artifacts"
    ## @brief Impide dos artefactos con la misma ruta dentro de un curso.
    # @details UniqueConstraint combina course_id y relative_path.
    # La restricción se basa en el destino de publicación y no declara unicidad por kind o por documento.
    __table_args__ = (UniqueConstraint("course_id", "relative_path"),)

    ## @brief Identifica internamente el artefacto generado.
    # @details Clave primaria entera independiente de la ruta de publicación y de la revisión del contenido.
    # Permite actualizar una fila existente al sustituir el Markdown generado.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Identifica el curso propietario del artefacto.
    # @details Clave foránea no nula hacia Course.id y parte de la unicidad de ruta.
    # ON DELETE CASCADE elimina el artefacto si el curso se borra físicamente.
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    ## @brief Vincula el artefacto a su documento de origen cuando procede.
    # @details Clave foránea nullable hacia Document.id; los resúmenes documentales la usan y el cuaderno
    # global puede carecer de ella.
    # ON DELETE SET NULL conserva el artefacto si se elimina físicamente el documento.
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    ## @brief Distingue el tipo de resultado Markdown almacenado.
    # @details Cadena no nula: los servicios utilizan summary para resúmenes y scratchpad para el cuaderno del
    # curso.
    # La columna no declara un Enum SQL; el servicio de artefactos aplica el contrato de cada trabajo.
    kind: Mapped[str] = mapped_column(String)
    ## @brief Guarda el destino de publicación relativo al directorio del curso.
    # @details Cadena no nula, normalmente situada bajo output, única junto con course_id.
    # Los servicios validan la ruta; el archivo de destino no sustituye al contenido persistido en la fila.
    relative_path: Mapped[str] = mapped_column(String)
    ## @brief Persiste el Markdown completo aceptado como resultado.
    # @details Columna Text no nula que sirve de fuente para la proyección a disco.
    # El servicio valida el resultado y limita sus bytes UTF-8 con Settings.max_artifact_bytes antes de
    # almacenarlo.
    content: Mapped[str] = mapped_column(Text)
    ## @brief Marca que el artefacto está pendiente de publicación o reparación.
    # @details Booleano no nulo con default Python True y server_default 1.
    # El alta comienza pendiente para que la escritura en disco pueda realizarse después de confirmar el
    # contenido en la base.
    projection_dirty: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    ## @brief Conserva el último diagnóstico de publicación del artefacto.
    # @details Columna Text nullable utilizada para inspeccionar fallos y reintentar la escritura en disco.
    # El Markdown aceptado permanece en content aunque su proyección no se haya completado.
    projection_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Versiona las sustituciones del contenido del artefacto.
    # @details Entero no nulo con default Python y server_default 1; el servicio lo incrementa al actualizar
    # el contenido.
    # Se contrasta con base_revision del trabajo para detectar resultados calculados sobre una versión
    # obsoleta.
    # @note El incremento corresponde al servicio de artefactos; la columna no declara un contador automático
    # SQL.
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    ## @brief Identifica el último trabajo cuyo resultado se aceptó para el artefacto.
    # @details Clave foránea nullable hacia Job.id, utilizada junto con las revisiones para detectar entregas
    # desactualizadas.
    # ON DELETE SET NULL conserva el artefacto cuando se elimina el trabajo de origen.
    last_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)


## @brief Enumera los contratos de trabajo reconocidos por el núcleo.
# @details Incluye generación por fragmento, juicios de calidad o duplicidad, resumen documental y
# actualización del cuaderno.
# Cada tipo determina la estructura de entrada y el procesamiento del resultado; Job.type sigue siendo una
# columna String.
JOB_TYPES = (
    "generate_chunk",
    "judge_qa",
    "judge_dedup",
    "summarize_document",
    "update_scratchpad",
)
## @brief Enumera los estados operativos de la cola.
# @details pending espera reclamación, claimed conserva una reserva, done registra aceptación y failed
# conserva un fallo.
# La recuperación de reservas vencidas puede reencolar tareas; estos nombres no constituyen un Enum SQL.
# @note Un resultado válido puede aceptarse tras vencer la reserva; un fallo no invalidado permite una entrega
# corregida.
JOB_STATUSES = ("pending", "claimed", "done", "failed")


## @brief Persiste una tarea de generación o auditoría y su estado de cola.
# @details Guarda contrato, contexto, prioridad, reclamaciones y vencimiento, con referencias opcionales a
# curso y fragmento.
# Los servicios controlan la reserva y los reintentos; la aceptación valida contenido y vigencia de origen.
# @note La reserva vencida no invalida por sí sola una entrega; claimed_by solo se exige como dueño en
# heartbeat y release.
class Job(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de trabajos.
    # @details El nombre jobs es utilizado por la cola y por las referencias de artefactos y decisiones del
    # juez.
    # Las filas conservan entradas y diagnósticos para procesar y revisar tareas remotas.
    __tablename__ = "jobs"

    ## @brief Identifica el trabajo en la cola y en las entregas de resultados.
    # @details Clave primaria entera utilizada por heartbeat, release y recepción del resultado.
    # También vincula artefactos y decisiones del juez con la tarea que los produjo.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Selecciona el contrato de entrada y resultado de la tarea.
    # @details Cadena no nula del vocabulario JOB_TYPES, interpretada por los servicios de generación y
    # resultados.
    # El modelo no declara un Enum SQL; el procesamiento rechaza tipos desconocidos.
    type: Mapped[str] = mapped_column(String)
    ## @brief Delimita el curso al que pertenece la tarea cuando existe.
    # @details Clave foránea nullable hacia Course.id; permite trabajos sin curso asociado.
    # ON DELETE CASCADE elimina los trabajos del curso cuando este se borra físicamente.
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=True
    )
    ## @brief Asocia la tarea a su fragmento de origen cuando procede.
    # @details Clave foránea nullable hacia DocumentChunk.id.
    # ON DELETE SET NULL conserva la tarea si el fragmento desaparece físicamente; la vigencia se comprueba
    # por separado.
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Persiste la entrada específica del contrato de trabajo.
    # @details JSON no nulo con default Python dict, que crea un objeto nuevo por inserción.
    # Puede incluir texto, contexto y versiones del origen capturadas al encolar para comprobar la vigencia
    # del resultado.
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    ## @brief Guarda el estado operativo de la tarea.
    # @details Cadena no nula e indexada con default Python pending y vocabulario JOB_STATUSES.
    # claimed representa una reserva temporal; done permite tratar otra entrega del mismo trabajo como ya
    # completada.
    # @note La aceptación no exige que siga claimed ni que el lease esté vigente; se comprueban contenido e
    # invalidación.
    status: Mapped[str] = mapped_column(String, default="pending", index=True)
    ## @brief Ordena la atención de las tareas pendientes.
    # @details Entero sin unidades, no nulo e indexado, con default Python 0.
    # La cola elige de mayor a menor prioridad y desempata por created_at ascendente.
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    ## @brief Registra el trabajador que reservó o entregó el trabajo.
    # @details Cadena nullable; heartbeat y release exigen que coincida con worker_id para actuar sobre una
    # reserva claimed.
    # La aceptación de resultados registra al trabajador que los entregó sin exigir coincidencia con el dueño
    # anterior.
    # @note Este campo no actúa como validación de propietario en el endpoint de resultados.
    claimed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    ## @brief Guarda el vencimiento de la reserva temporal.
    # @details DateTime UTC sin tzinfo, nullable e indexado; claim y heartbeat calculan el vencimiento con
    # lease_minutes.
    # La recuperación de reservas caducadas reencola o falla la tarea según attempts y job_max_attempts.
    # @note El vencimiento permite recuperar la tarea, pero no bloquea por sí mismo un resultado tardío
    # válido.
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, index=True
    )
    ## @brief Cuenta las reclamaciones de trabajo consumidas.
    # @details Entero no nulo con default Python 0; claim suma uno y release devuelve uno, sin bajar de cero.
    # heartbeat no consume intentos; la recuperación compara este total con job_max_attempts al caducar la
    # reserva.
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    ## @brief Conserva el diagnóstico del fallo o de la invalidación de la tarea.
    # @details Columna Text nullable usada para inspeccionar problemas de ejecución, agotamiento de intentos o
    # resultados rechazados.
    # La aceptación de un resultado válido limpia el diagnóstico al marcar done.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    ## @brief Marca la invalidación del trabajo por una procedencia o versión obsoleta.
    # @details DateTime UTC sin tzinfo y nullable; una fecha impide aplicar el resultado del trabajo.
    # La ingesta o los conflictos de versiones pueden establecerla; un resultado inválido por contenido no
    # siempre lo invalida.
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


## @brief Conserva una decisión reversible de calidad o duplicidad.
# @details Persiste veredicto, explicación, preguntas implicadas y posible trabajo de origen en
# judge_decisions.
# El estado editorial anterior y las huellas de contenido permiten revisar o revertir sus efectos sin perder
# trazabilidad.
class JudgeDecision(TimestampMixin, Base):
    ## @brief Identifica la tabla persistente de decisiones del juez.
    # @details El nombre judge_decisions almacena la auditoría de calidad y duplicidad, incluidas decisiones
    # ya revertidas.
    # Las referencias a preguntas y trabajos declaran por separado qué se elimina o conserva ante un borrado
    # físico.
    __tablename__ = "judge_decisions"

    ## @brief Identifica internamente una decisión de auditoría.
    # @details Clave primaria entera utilizada para consultar o revertir una decisión concreta.
    # Es independiente del trabajo que pudo producirla y de las preguntas evaluadas.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ## @brief Distingue una auditoría de calidad de una de duplicidad.
    # @details Cadena no nula; los servicios utilizan qa para calidad y dedup para duplicidad.
    # Determina la interpretación del veredicto y de la segunda pregunta, sin imponer un Enum SQL.
    kind: Mapped[str] = mapped_column(String)
    ## @brief Identifica la pregunta principal evaluada.
    # @details Clave foránea no nula e indexada hacia Question.id.
    # ON DELETE CASCADE elimina la decisión si se borra físicamente esa pregunta.
    question_id: Mapped[str] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), index=True
    )
    ## @brief Identifica la segunda pregunta comparada en un juicio de duplicidad.
    # @details Clave foránea nullable hacia Question.id, opcional en las auditorías de calidad.
    # ON DELETE SET NULL conserva la decisión y la referencia principal si desaparece la pregunta relacionada.
    related_question_id: Mapped[str | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Guarda el resultado de la auditoría o del descarte automático.
    # @details Cadena no nula cuya interpretación depende de kind.
    # Los servicios pueden suspender una pregunta por un veredicto negativo; la columna no modifica el estado
    # por sí sola.
    verdict: Mapped[str] = mapped_column(String)
    ## @brief Conserva la justificación textual de la decisión.
    # @details Columna Text no nula con default Python de cadena vacía.
    # Permite revisar los motivos del resultado sin depender de la disponibilidad del trabajador que lo
    # produjo.
    reasoning: Mapped[str] = mapped_column(Text, default="")
    ## @brief Vincula la decisión con el trabajo que la originó cuando existe.
    # @details Clave foránea nullable hacia Job.id, que admite decisiones sin una tarea asociada.
    # ON DELETE SET NULL conserva la auditoría si se elimina ese trabajo de la cola.
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    ## @brief Indica si ya se aplicó la reversión de la decisión.
    # @details Booleano no nulo con default Python False, utilizado para evitar repetir sus efectos.
    # Revertir una decisión no garantiza reactivar la pregunta si quedan otras causas de suspensión.
    reverted: Mapped[bool] = mapped_column(Boolean, default=False)
    ## @brief Conserva el estado editorial recuperable anterior al juicio.
    # @details Cadena nullable del vocabulario editorial, utilizada al revertir una decisión que alteró la
    # pregunta.
    # Los servicios pueden propagar este estado al encadenar decisiones negativas para preservar la situación
    # restaurable.
    previous_status: Mapped[str | None] = mapped_column(String, nullable=True)
    ## @brief Conserva si la suspensión anterior dependía de la fuente.
    # @details Booleano nullable que acompaña a previous_status como instantánea del estado editorial previo.
    # La restauración debe comprobar la vigencia del origen y las demás decisiones, además de recuperar esta
    # marca.
    previous_source_suspended: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ## @brief Registra cuándo se revirtió la decisión.
    # @details DateTime UTC sin tzinfo y nullable; complementa reverted para conservar el instante de la
    # reversión.
    # La marca corresponde a la operación de auditoría y no a una fecha de repaso de la pregunta.
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ## @brief Identifica la versión del contenido de la pregunta principal evaluada.
    # @details Cadena nullable de 64 caracteres destinada a una huella SHA-256 del contenido.
    # Las excepciones de duplicidad se vinculan a esta versión para no trasladar el juicio a contenido editado
    # posteriormente.
    question_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ## @brief Identifica la versión evaluada de la pregunta relacionada.
    # @details Cadena nullable de 64 caracteres destinada a la huella SHA-256 del segundo contenido comparado.
    # Se utiliza junto con question_content_hash para reconocer la pareja de versiones a la que corresponde el
    # juicio.
    related_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
