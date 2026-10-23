## @file artifacts.py
# @brief Almacena artefactos Markdown y publica proyecciones reparables tras el commit exterior.
# @details La base de datos conserva el contenido, su revisión y la marca dirty;
# el disco es una proyección derivada. Las intenciones de publicación pertenecen
# a transacciones concretas de la sesión: un savepoint confirmado las promueve
# a su padre y un rollback las descarta. La reparación lee sesiones independientes
# y serializa cada snapshot y su reemplazo de archivo mediante BEGIN IMMEDIATE.
# @note El llamador confirma o revierte el almacenamiento; la reparación sí
# confirma sus propias transacciones y no forma un commit atómico con el disco.
"""Artefactos Markdown persistentes, publicados solo tras el commit exterior."""

import logging

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import Settings
from ..models import Course, Document, GeneratedArtifact, Job
from .paths import course_path, validate_relative
from .projection import _atomic_write

## @brief Logger del módulo para fallos de publicación posteriores al almacenamiento.
# @details Obtiene el logger identificado por __name__; los callbacks registran
# excepciones y la reparación informa de errores recuperables por artefacto.
# @note Logger compartido que devuelve logging.getLogger(__name__).
# @note No instala handlers ni modifica la configuración global de logging.
logger = logging.getLogger(__name__)
## @brief Clave de session.info que contiene las intenciones de publicación.
# @details El valor asociado es un mapa de transacción a mapas artifact_id →
# Settings. Repetir un artefacto dentro de la misma transacción sustituye sus
# settings; confirmar un savepoint fusiona sus entradas con las del padre.
# @note Cadena literal "artifact_projections".
# @note Las intenciones son efímeras; projection_dirty persiste la necesidad de
# reparación aunque termine la sesión o falle la publicación posterior al commit.
_PENDING = "artifact_projections"
## @brief Clave de session.info que indica si se instalaron los callbacks.
# @details Un valor verdadero evita registrar de nuevo after_commit y
# after_transaction_end al almacenar más artefactos en la misma sesión.
# @note Cadena literal "artifact_projection_events".
# @note El indicador permanece entre transacciones de la sesión; no contiene
# intenciones ni se elimina al consumir o descartar el mapa _PENDING.
_EVENTS = "artifact_projection_events"


## @brief Señala que el resultado Markdown entra en conflicto con la versión vigente.
# @details Especializa ValueError para distinguir un snapshot obsoleto de un
# contenido inválido. store_artifact la utiliza ante cambios de origen o destino,
# entregas anteriores a last_job_id y artefactos heredados sin base_revision.
# @note Instancia de ArtifactConflictError con el motivo recibido en sus argumentos.
# @exception ArtifactConflictError La emite store_artifact cuando sus comprobaciones
# de versiones impiden aplicar el resultado; la clase no realiza esas comprobaciones.
# @note El despachador de resultados la convierte en ResultConflictError; la
# excepción por sí misma no revierte la sesión ni invalida el trabajo.
class ArtifactConflictError(ValueError):
    pass


## @brief Obtiene el snapshot ordenado de revisiones de los resúmenes de un curso.
# @details Consulta GeneratedArtifact por course_id y kind="summary", ordena por
# id y convierte cada fila en un diccionario con artifact_id y revision. La lista
# detecta altas, bajas y cambios de revisión al compararla con source_versions
# guardado al encolar un scratchpad; no incluye contenido ni proyecciones de disco.
# @param session Sesión SQLAlchemy que determina la vista transaccional consultada.
# @param course_id Identificador del curso cuyos resúmenes se enumeran.
# @return Lista de diccionarios {"artifact_id": int, "revision": int}, ordenada
# por identificador; lista vacía si no hay resúmenes para ese curso.
# @exception SQLAlchemyError Se propaga si falla la consulta o su autoflush.
# @note No confirma ni bloquea escritores por sí sola. El snapshot puede incluir
# cambios de la propia sesión; el llamador debe mantener la transacción que lo protege.
def source_versions(session, course_id):
    return [{"artifact_id": row.id, "revision": row.revision} for row in session.scalars(
        select(GeneratedArtifact).where(GeneratedArtifact.course_id == course_id,
                                       GeneratedArtifact.kind == "summary").order_by(GeneratedArtifact.id))]


## @brief Extrae Markdown válido y acotado en bytes desde los alias del resultado.
# @details Exige un diccionario y al menos uno de markdown/text como cadena con
# contenido distinto de espacios. Si aparecen ambos deben coincidir exactamente.
# values conserva el orden markdown, text; size mide la codificación UTF-8 y solo
# rechaza tamaños mayores que max_artifact_bytes. No normaliza ni recorta el texto.
# @param result Objeto del worker con markdown, text o ambos alias idénticos.
# @param settings Configuración cuyo max_artifact_bytes limita el tamaño codificado.
# @return La cadena original de markdown o, si falta, de text, incluidos sus espacios.
# @exception ValueError Si result no es un diccionario, faltan alias, contienen
# valores no textuales o vacíos, difieren, no se pueden codificar en UTF-8 o exceden
# el límite. El fallo UnicodeError se encadena como causa del ValueError.
# @note No modifica result ni settings y no accede a la base de datos o al disco.
def _markdown(result: dict, settings: Settings) -> str:
    if not isinstance(result, dict):
        raise ValueError("result debe ser un objeto con markdown o text")
    values = [result[key] for key in ("markdown", "text") if key in result]
    if not values or any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("markdown/text debe ser texto no vacío")
    if len(values) == 2 and values[0] != values[1]:
        raise ValueError("markdown y text son contradictorios")
    try:
        size = len(values[0].encode("utf-8"))
    except UnicodeError as exc:
        raise ValueError("markdown/text debe ser UTF-8 válido") from exc
    if size > settings.max_artifact_bytes:
        raise ValueError("artefacto supera max_artifact_bytes")
    return values[0]


## @brief Valida y prepara un artefacto con control de versiones y publicación diferida.
# @details Valida primero el Markdown y carga el curso. Para summarize_document
# exige payload.document_id entero positivo, excluyendo bool, documento del mismo
# curso no borrado y, si existe content_hash, texto igual al hash vigente. El Core
# fija kind y relative_path: summary en output/summaries/<id>/summary.md o scratchpad
# en output/scratchpad/course.md; el worker no determina el destino.
# Busca el artefacto por curso/ruta. Rechaza job.id menor que last_job_id; si el
# existente no tiene last_job_id exige base_revision, incluso para datos heredados.
# Cuando se proporciona base_revision la compara con la revisión actual, o cero
# si falta el destino. Para scratchpad, source_versions opcional debe igualar la
# lista ordenada vigente de resúmenes. Estos snapshots se comparan, no se completan
# ni se exigen universalmente; la función no adquiere por sí misma un bloqueo SQL.
# Crea el artefacto con la revisión inicial del modelo o incrementa la existente;
# asigna last_job_id, documento, tipo y contenido, marca projection_dirty y limpia
# projection_error. flag_modified fuerza la actualización aunque la instancia
# conserve valores anteriores a una reparación hecha desde otra sesión. flush
# materializa el identificador y las restricciones sin confirmar la transacción.
# Registra los callbacks una vez y guarda Settings por artefacto en la transacción
# anidada actual o la exterior. Un commit de savepoint promueve la intención;
# solo el commit exterior inicia la publicación del contenido confirmado.
# @param session Sesión con la transacción del llamador y sus intenciones en info.
# @param job Trabajo persistido de tipo summarize_document o update_scratchpad,
# con curso, identificador y payload compatibles con ese tipo.
# @param result Diccionario con Markdown en los alias markdown/text admitidos.
# @param settings Configuración de tamaño y destino conservada para la publicación.
# @return Diccionario {"artifact_id": int, "relative_path": str} del artefacto preparado.
# @exception ArtifactConflictError Si cambió el hash de origen, existe un last_job_id
# posterior, falta base_revision en un destino sin last_job_id, difiere la revisión
# de destino o cambiaron los resúmenes indicados por source_versions.
# @exception ValueError Por Markdown inválido, curso inexistente, tipo de trabajo
# no admitido, document_id inválido, documento ausente/ajeno/borrado o content_hash
# no textual. Los conflictos son la subclase ArtifactConflictError descrita arriba.
# @exception SQLAlchemyError Se propaga al fallar consultas, autoflush o flush,
# incluidas las restricciones de persistencia del artefacto.
# @note No hace commit, rollback ni escribe archivos. El llamador debe proteger
# las comparaciones de versiones y confirmar junto con el estado del job, o revertir
# los cambios tras un error. No comprueba invalidated_at ni evita por sí sola
# reaplicar el mismo job; esa aceptación corresponde a la capa que la invoca.
def store_artifact(session: Session, job: Job, result: dict, settings: Settings) -> dict:
    """Valida y guarda el resultado sin commit ni escrituras al filesystem."""
    content = _markdown(result, settings)
    course = session.get(Course, job.course_id) if job.course_id is not None else None
    if course is None:
        raise ValueError("curso del trabajo inexistente")

    document_id = None
    if job.type == "summarize_document":
        payload = job.payload
        document_id = payload.get("document_id") if isinstance(payload, dict) else None
        if type(document_id) is not int or document_id <= 0:
            raise ValueError("payload.document_id debe ser un entero positivo")
        document = session.get(Document, document_id)
        if (document is None or document.course_id != course.id
                or document.deleted_at is not None):
            raise ValueError("documento origen inexistente o ajeno al curso")
        if "content_hash" in payload and not isinstance(payload["content_hash"], str):
            raise ValueError("content_hash debe ser texto")
        if "content_hash" in payload and payload["content_hash"] != document.content_hash:
            raise ArtifactConflictError("versión del documento origen ya no es vigente")
        kind = "summary"
        relative_path = f"output/summaries/{document.id}/summary.md"
    elif job.type == "update_scratchpad":
        kind = "scratchpad"
        relative_path = "output/scratchpad/course.md"
    else:
        raise ValueError("tipo de trabajo sin artefacto Markdown")

    artifact = session.scalar(select(GeneratedArtifact).where(
        GeneratedArtifact.course_id == course.id,
        GeneratedArtifact.relative_path == relative_path,
    ))
    if artifact is not None and artifact.last_job_id is not None and job.id < artifact.last_job_id:
        raise ArtifactConflictError("un resultado posterior ya sustituyó este artefacto")
    if artifact is not None and artifact.last_job_id is None and "base_revision" not in (job.payload or {}):
        raise ArtifactConflictError("artefacto heredado sin snapshot; vuelve a encolar manualmente")
    if "base_revision" in (job.payload or {}) and job.payload["base_revision"] != (artifact.revision if artifact else 0):
        raise ArtifactConflictError("artefacto modificado desde el encolado")
    if job.type == "update_scratchpad":
        payload = job.payload or {}
        if "source_versions" in payload and payload["source_versions"] != source_versions(session, course.id):
            raise ArtifactConflictError("los resúmenes cambiaron desde el encolado")
    if artifact is None:
        artifact = GeneratedArtifact(course_id=course.id, relative_path=relative_path)
        session.add(artifact)
    else:
        artifact.revision += 1
    artifact.last_job_id = job.id
    artifact.document_id = document_id
    artifact.kind = kind
    artifact.content = content
    artifact.projection_dirty = True
    artifact.projection_error = None
    for name in ("content", "projection_dirty", "projection_error"):
        flag_modified(artifact, name)
    session.flush()

    if not session.info.get(_EVENTS):
        event.listen(session, "after_commit", _after_commit)
        event.listen(session, "after_transaction_end", _after_transaction_end)
        session.info[_EVENTS] = True
    transaction = session.get_nested_transaction() or session.get_transaction()
    session.info.setdefault(_PENDING, {}).setdefault(transaction, {})[artifact.id] = settings
    return {"artifact_id": artifact.id, "relative_path": relative_path}


## @brief Promueve intenciones de savepoint o publica tras el commit exterior.
# @details Callback after_commit: pending referencia las intenciones de la sesión
# y nested identifica el savepoint que acaba de confirmarse. Si existe, retira su
# mapa y lo fusiona con el del padre mediante update; las entradas promovidas
# sustituyen settings previos para el mismo artefacto y no escriben al disco aún.
# Sin savepoint, retira _PENDING de session.info y recorre los mapas acumulados;
# cada artifact_id se repara por separado con su Settings y una sesión nueva.
# @param session Sesión que acaba de confirmar una transacción o liberar un savepoint.
# @return None; las intenciones quedan promovidas o consumidas.
# @exception Exception Se captura únicamente alrededor de get_bind y de cada
# _repair_artifacts si falla obtener el bind o reparar ese artefacto; se registra
# con traceback y no se propaga por esa vía, continuando con las demás intenciones.
# @note El commit ya ocurrió: un fallo de publicación no lo revierte y dirty
# permite reparar después;
# si ni siquiera pudo registrarse el error en BD, el detalle solo queda en el log.
def _after_commit(session: Session) -> None:
    pending = session.info.get(_PENDING, {})
    nested = session.get_nested_transaction()
    if nested is not None:
        staged = pending.pop(nested, {})
        if staged:
            pending.setdefault(nested.parent, {}).update(staged)
        return
    session.info.pop(_PENDING, None)
    for staged in pending.values():
        for artifact_id, settings in staged.items():
            try:
                _repair_artifacts(session.get_bind(), settings, [artifact_id])
            except Exception:
                logger.exception("No se pudo publicar el artefacto %s", artifact_id)


## @brief Elimina las intenciones de una transacción terminada sin publicarlas.
# @details Callback after_transaction_end: retira de pending la entrada de
# transaction. Un savepoint confirmado ya transfirió sus intenciones al padre en
# _after_commit; uno revertido las pierde aquí. Al terminar la transacción raíz,
# o quedar el mapa vacío, elimina también _PENDING de session.info. El cierre de
# una sesión sin commit descarta así las intenciones aún no confirmadas.
# @param session Sesión propietaria del mapa de intenciones.
# @param transaction Transacción terminada; parent distingue la raíz de las anidadas.
# @return None; solo queda, si procede, el mapa de otras transacciones vigentes.
# @note No hace commit/rollback, no escribe al disco y conserva _EVENTS. El rollback
# de SQLAlchemy revierte los datos dirty de esa transacción; este callback limpia
# únicamente las intenciones en memoria y no define excepciones de dominio propias.
def _after_transaction_end(session: Session, transaction) -> None:
    pending = session.info.get(_PENDING, {})
    pending.pop(transaction, None)
    if transaction.parent is None or not pending:
        session.info.pop(_PENDING, None)


## @brief Reintenta todas las proyecciones de artefactos persistidas como dirty.
# @details Delega en _repair_artifacts sin filtro de identificadores. La selección
# inicial enumera los dirty en orden de id; cada artefacto vuelve a leerse y se
# publica bajo su propia transacción, sin utilizar instancias de la sesión llamadora.
# @param bind Engine o conexión SQLAlchemy con la que se abren las sesiones de reparación.
# @param settings Configuración usada para resolver las rutas de publicación.
# @return Diccionario {"projected": int, "failed": int}; cuenta escrituras correctas
# y errores de proyección capturados, no las filas desaparecidas o ya limpias.
# @exception SQLAlchemyError Se propaga si falla la selección, la adquisición del
# bloqueo, una lectura o el commit de la reparación; esos fallos no suman failed.
# @note Confirma sus propias sesiones. Los errores de ruta/escritura capturados
# quedan en projection_error y mantienen dirty para otro intento; no repite jobs.
def repair_artifacts(bind, settings: Settings) -> dict:
    """Reintenta las proyecciones dirty usando únicamente contenido confirmado."""
    return _repair_artifacts(bind, settings)


## @brief Publica snapshots persistidos y registra por artefacto el resultado reparable.
# @details stats acumula projected y failed. Con artifact_ids=None consulta los
# identificadores dirty ordenados por id; con una lista utiliza su orden, sin
# deduplicarla, y una lista vacía no procesa nada. Cada identificador abre una sesión
# nueva, ejecuta BEGIN IMMEDIATE y vuelve a leer la fila: si falta o está limpia
# se omite y el cierre libera la transacción sin contarla.
# El bloqueo SQLite serializa la lectura del snapshot, el reemplazo del archivo y
# la limpieza de dirty frente a otros escritores. Resuelve el curso y valida la
# ruta dentro de su directorio; _atomic_write usa un temporal UTF-8 en el mismo
# directorio, flush/fsync y os.replace, de modo que cada reemplazo es atómico.
# Si la proyección falla con las excepciones capturadas guarda str(exc), incrementa
# failed y conserva dirty; si termina, limpia dirty/error e incrementa projected.
# Cada fila procesada se confirma antes de continuar: el lote no es todo o nada.
# @param bind Engine o conexión SQLAlchemy compatible con BEGIN IMMEDIATE de SQLite.
# @param settings Configuración de la raíz de datos y de las rutas del curso.
# @param artifact_ids Lista opcional de identificadores; None selecciona todos los dirty.
# @return Diccionario {"projected": int, "failed": int} con los intentos contabilizados.
# @exception SQLAlchemyError Se propaga al fallar selección, BEGIN IMMEDIATE,
# lecturas o commit, incluso dentro del intento de proyección; no se captura como
# un fallo de disco y el cierre revierte la transacción pendiente de esa sesión.
# @exception OSError Se captura solo dentro del intento de proyección por fallos
# al resolver rutas, crear directorios/temporales, escribir, sincronizar, reemplazar
# o limpiar el temporal; guarda el motivo en projection_error y mantiene dirty.
# @exception ValueError Se captura solo dentro del intento de proyección por curso
# inexistente, ruta insegura (UnsafePathError) o contenido persistido que no pueda
# codificarse en UTF-8 (UnicodeError); guarda el motivo y mantiene dirty.
# @exception RuntimeError Se captura solo dentro del intento de proyección si la
# resolución de rutas lo produce, por ejemplo por un bucle de enlaces simbólicos
# en una versión de pathlib que lo señale así; guarda el motivo y mantiene dirty.
# @note Las tres categorías capturadas no se propagan por esa vía si el commit
# posterior funciona; cada una incrementa failed y genera un aviso en el log.
# BD y disco no comparten atomicidad: si el reemplazo funciona y falla el commit,
# el archivo puede estar actualizado y dirty seguirá pendiente para otro intento.
# Las filas anteriores del lote ya confirmadas se conservan ante un fallo posterior.
def _repair_artifacts(bind, settings: Settings, artifact_ids: list[int] | None = None) -> dict:
    stats = {"projected": 0, "failed": 0}
    if artifact_ids is None:
        with Session(bind=bind) as session:
            artifact_ids = list(session.scalars(select(GeneratedArtifact.id).where(
                GeneratedArtifact.projection_dirty.is_(True),
            ).order_by(GeneratedArtifact.id)))
    for artifact_id in artifact_ids:
        with Session(bind=bind) as session:
            session.execute(text("BEGIN IMMEDIATE"))
            artifact = session.get(GeneratedArtifact, artifact_id)
            if artifact is None or not artifact.projection_dirty:
                continue
            try:
                course = session.get(Course, artifact.course_id)
                if course is None:
                    raise ValueError("curso del artefacto inexistente")
                path = course_path(settings, course.slug, validate_relative(artifact.relative_path))
                _atomic_write(path, artifact.content)
            except (OSError, ValueError, RuntimeError) as exc:
                artifact.projection_error = str(exc)
                stats["failed"] += 1
                logger.warning("Proyección pendiente para artefacto %s: %s", artifact_id, exc)
            else:
                artifact.projection_dirty = False
                artifact.projection_error = None
                stats["projected"] += 1
            session.commit()
    return stats
