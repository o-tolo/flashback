## @file mobile_sync.py
# @brief Réplica móvil parcial mediante bootstrap histórico, deltas y cursores HMAC.
# @details Las revisiones de sync_changes aportan los snapshots que se proyectan
# para el cliente. Los cursores vinculan la posición al protocolo, a la época del
# almacén y a la huella de configuración; el bootstrap conserva además su corte.
# @note La lectura abre una transacción explícita y deja su cierre al llamador.
"""Réplica parcial con snapshots históricos y cursores firmados."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import Settings
from ..mobile_dto import SyncPage, SyncRecord
from ..models import SyncMeta
from ..scheduler.fsrs import DEFAULT_WEIGHTS
from .mcq import is_valid_mcq
from .planning import daily_usage
from .questions import review_state_is_valid

## @brief Versión del formato de cursor utilizado por la réplica móvil.
# @details Se incorpora como v al cuerpo firmado y se compara al decodificarlo.
# Una diferencia de versión en un cursor con firma válida requiere otro bootstrap.
# @note Entero constante 1, independiente de la versión del planificador.
# @note Su asignación no accede a la base de datos ni realiza commit.
PROTOCOL_VERSION = 1


## @brief Construye los parámetros publicados y usados para identificar la configuración.
# @details Copia scheduler.w a una lista, o DEFAULT_WEIGHTS si falta ese atributo,
# y publica scheduler.version junto a la zona horaria, las cuotas diarias y el
# número de distractores de settings. Fija desired_retention a 0.9,
# selection_version a weighted-finish-v1 y offline_rescheduling a False.
# La huella de este diccionario vincula los cursores a esos valores concretos.
# @param settings Configuración con user_timezone, new_questions_per_day,
# daily_question_budget, daily_review_goal y distractors_shown.
# @param scheduler Planificador con version y, opcionalmente, pesos iterables en w.
# @return Diccionario con scheduler_version, weights, desired_retention,
# user_timezone, new_questions_per_day, daily_question_budget, daily_review_goal,
# distractors_shown, selection_version y offline_rescheduling.
# @exception AttributeError Si falta alguno de los atributos leídos directamente.
# @exception TypeError Si los pesos elegidos no se pueden convertir en una lista.
# @note No valida los valores ni modifica settings o scheduler; no realiza commit.
def parameters(settings, scheduler):
    return {"scheduler_version": scheduler.version, "weights": list(getattr(scheduler, "w", DEFAULT_WEIGHTS)),
            "desired_retention": 0.9, "user_timezone": settings.user_timezone,
            "new_questions_per_day": settings.new_questions_per_day,
            "daily_question_budget": settings.daily_question_budget,
            "daily_review_goal": settings.daily_review_goal,
            "distractors_shown": settings.distractors_shown,
            "selection_version": "weighted-finish-v1", "offline_rescheduling": False}


## @brief Obtiene la huella SHA-256 de los parámetros de réplica.
# @details Serializa params con json.dumps y sort_keys=True, codifica el JSON
# como UTF-8 y calcula su resumen. El orden de inserción de las claves no altera
# la huella; sí pueden alterarla los valores y el orden de las listas de pesos.
# @param params Parámetros serializables como JSON que condicionan la réplica.
# @return Cadena hexadecimal de 64 caracteres con el resumen SHA-256 del JSON.
# @exception TypeError Si hay valores no serializables o claves que no se pueden ordenar.
# @exception ValueError Si la serialización encuentra referencias circulares.
# @note No modifica params ni accede a la base de datos; no realiza commit.
def _fingerprint(params):
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


## @brief Serializa y firma la posición de una lectura de sincronización.
# @details El cuerpo contiene v, epoch, config, kind, after y watermark en JSON
# compacto con claves ordenadas. Se codifica como Base64 URL sin relleno y se
# firma esa cadena con HMAC-SHA256 usando meta.secret; el cuerpo sigue siendo
# legible. epoch identifica la época del almacén y config su configuración.
# @param meta Metadatos SyncMeta que aportan epoch y la clave privada secret.
# @param config Huella de los parámetros publicados con la página.
# @param kind Tipo de lectura que el llamador desea vincular: bootstrap o changes.
# @param after Secuencia ya recorrida; la continuación leerá secuencias mayores.
# @param watermark Corte histórico del bootstrap; None por defecto para changes.
# @return Cursor textual formado por cuerpo Base64, un punto y firma hexadecimal.
# @exception TypeError Si algún campo del cuerpo no es serializable como JSON.
# @exception AttributeError Si faltan epoch o secret, o secret no permite encode.
# @note Firma los valores recibidos sin comprobar sus rangos ni el tipo de lectura;
# no modifica meta, no rota la clave y no realiza commit.
def _encode(meta, config, kind, after, watermark=None):
    data = {"v": PROTOCOL_VERSION, "epoch": meta.epoch, "config": config,
            "kind": kind, "after": after, "watermark": watermark}
    body = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    # Base64 transporta el JSON; el HMAC con meta.secret permite detectar alteraciones del cuerpo firmado.
    signature = hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


## @brief Verifica un cursor firmado y recupera sus posiciones de lectura.
# @details Separa cuerpo y firma, compara el HMAC-SHA256 con compare_digest y
# solo después decodifica Base64 y JSON. Una firma válida permite comparar v,
# epoch y config con el contexto actual. kind debe coincidir con el solicitado;
# after debe ser exactamente int, sin aceptar bool, y estar entre cero y maximum.
# En bootstrap también exige un watermark de tipo int entre after y maximum.
# @param cursor Cadena cuerpo.firma recibida del cliente.
# @param meta Metadatos actuales con secret para verificar y epoch para comparar.
# @param config Huella de configuración esperada para esta lectura.
# @param kind Tipo de lectura esperado; determina si se comprueba watermark.
# @param maximum Mayor secuencia visible en la transacción de lectura.
# @return Diccionario JSON decodificado con el contexto y las posiciones verificadas.
# @exception HTTPException Con estado 410 y cursor_obsolete si una firma válida
# contiene otra versión, época o configuración; con estado 400 e invalid_cursor
# ante formato, firma, codificación, campos o posiciones inválidos capturados.
# Ambos errores incluyen bootstrap_required=True.
# @note No aplica caducidad temporal ni comprueba watermark para changes. Una
# firma que no coincide, incluso tras cambiar secret, produce 400; no hay commit.
def _decode(cursor, meta, config, kind, maximum):
    try:
        body, signature = cursor.split(".")
        # Se comprueba la firma antes de interpretar los campos del cursor.
        if not hmac.compare_digest(signature, hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        # Un protocolo, epoch o config distinto exige reiniciar con bootstrap y devuelve 410.
        if data["v"] != PROTOCOL_VERSION or data["epoch"] != meta.epoch or data["config"] != config:
            raise HTTPException(410, {"code": "cursor_obsolete", "bootstrap_required": True})
        # kind debe coincidir con la lectura; after debe ser un entero entre 0 y maximum.
        # En bootstrap, watermark también debe ser entero y quedar entre after y maximum.
        if data["kind"] != kind or type(data["after"]) is not int or not 0 <= data["after"] <= maximum:
            raise ValueError()
        if kind == "bootstrap" and (type(data["watermark"]) is not int or not data["after"] <= data["watermark"] <= maximum):
            raise ValueError()
        return data
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError) as exc:
        raise HTTPException(400, {"code": "invalid_cursor", "bootstrap_required": True}) from exc


## @brief Convierte una fecha de snapshot en un datetime con zona UTC.
# @details Conserva None, interpreta las cadenas mediante datetime.fromisoformat
# y acepta directamente los datetime. A una fecha sin zona le asigna UTC sin
# desplazar su hora; una fecha con zona se convierte preservando el instante.
# @param value None, cadena ISO o datetime procedente del snapshot histórico.
# @return None si no hay fecha, o datetime con tzinfo UTC en los demás casos válidos.
# @exception ValueError Si una cadena no representa una fecha ISO aceptada.
# @exception AttributeError Si el valor no textual carece de la interfaz datetime usada.
# @note No modifica el valor recibido ni accede a la base de datos; no realiza commit.
def _utc(value):
    if value is None:
        return None
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    return instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)


## @brief Proyecta una revisión histórica como entidad móvil completa o baja.
# @details Interpreta payload como JSON si es una cadena; una operación delete
# o un payload nulo produce una baja. Para question también marca como baja el
# snapshot que no sea active y mcq, cuyo estado falle review_state_is_valid o
# cuyo contenido falle is_valid_mcq con settings. Los predicados se evalúan con
# cortocircuito y no garantizan que un snapshot mal estructurado sea tolerado.
# En preguntas admitidas normaliza state.due y state.last_review a UTC; en las
# demás entidades vivas normaliza created_at y updated_at. Conserva entity,
# entity_id y seq como identidad y revisión, incluso cuando data pasa a None.
# @param row Mapping de sync_changes con payload, operation, entity, entity_id y seq.
# @param settings Configuración usada por el filtro del contenido de opción múltiple.
# @return SyncRecord con deleted=True y data=None para una baja, o con el snapshot
# completo convertido al DTO correspondiente para una entidad admitida.
# @exception json.JSONDecodeError Si el payload textual no contiene JSON válido.
# @exception KeyError Si faltan claves que la proyección necesita leer.
# @exception TypeError Si la estructura o los tipos del snapshot impiden aplicar sus filtros.
# @exception ValueError Si una fecha textual no se puede interpretar como ISO.
# @exception pydantic.ValidationError Si el registro proyectado incumple el esquema del DTO.
# @note Si payload ya es un diccionario, la normalización modifica sus fechas
# en memoria, incluidas las del estado anidado. No ejecuta escrituras ni commit.
def project_record(row, settings: Settings) -> SyncRecord:
    # payload es la versión histórica de la entidad en seq; una baja o payload nulo produce un tombstone.
    data = row["payload"]
    if isinstance(data, str):
        data = json.loads(data)
    deleted = row["operation"] == "delete" or data is None
    if not deleted and row["entity"] == "question":
        # Las preguntas que incumplen los filtros móviles también se proyectan como bajas para el cliente.
        deleted = (data["status"] != "active" or data["type"] != "mcq" or not review_state_is_valid(data["state"])
                   or not is_valid_mcq(data["payload"], settings))
        if not deleted:
            data["state"]["due"] = _utc(data["state"]["due"])
            data["state"]["last_review"] = _utc(data["state"]["last_review"])
    elif not deleted:
        for key in ("created_at", "updated_at"):
            data[key] = _utc(data[key])
    # El tombstone conserva entidad, ID y revisión, y envía deleted=True con data=None.
    return SyncRecord(entity=row["entity"], id=row["entity_id"], revision=row["seq"],
                      deleted=deleted, data=None if deleted else data)


## @brief Lee una página consistente del bootstrap o de los deltas de la réplica.
# @details Ejecuta BEGIN explícito para fijar un snapshot también con sqlite3
# legacy, obtiene SyncMeta con id=1 y calcula params, su huella config y maximum,
# el mayor seq visible o cero. Sin cursor, el bootstrap parte de after=0 y fija
# watermark=maximum; changes exige cursor. Un bootstrap continuado conserva el
# corte firmado, mientras changes usa como corte el maximum de cada llamada.
# Consulta after < seq <= watermark en orden ascendente. En bootstrap selecciona
# solo la última revisión de cada entidad hasta el corte, incluidas sus bajas;
# en changes conserva todas las revisiones del intervalo. Lee limit+1 filas para
# calcular has_more y proyecta las primeras limit desde sus payload históricos.
# La posición avanza al último seq seleccionado si quedan filas, o a watermark
# al agotar el intervalo. Se calcula antes de omitir las bajas del bootstrap,
# por lo que una página sin registros visibles también puede hacer avanzar el
# cursor. Los deltas conservan las bajas para retirar contenido del cliente.
# next_cursor continúa el mismo tipo de lectura; changes_cursor queda en None
# mientras hay más filas y, al terminar, continúa changes después de watermark.
# generated_at es el instante UTC de generación. daily_usage cuenta revisiones
# y primeras respuestas por pregunta en el día local de settings; los remanentes
# de las cuotas se acotan a cero y no se deducen del tamaño de la página.
# @param session Sesión con SyncMeta inicializado, apta para ejecutar BEGIN explícito.
# @param settings Configuración de parámetros, filtro MCQ y consumo del día local.
# @param scheduler Planificador que aporta la versión y los pesos publicados.
# @param kind bootstrap para el estado al corte o changes para las revisiones sucesivas.
# @param cursor Cursor firmado de continuación, o None al iniciar un bootstrap.
# @param limit Número positivo de filas históricas por página, antes del filtro de bajas.
# @return SyncPage con registros, cursores, has_more, parámetros y consumo diario;
# records puede estar vacío aunque has_more sea True.
# @exception HTTPException Con estado 400 si changes carece de cursor o el cursor
# es inválido; con estado 410 si su firma es válida y su contexto está obsoleto.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla BEGIN o alguna lectura SQL,
# incluida una sesión cuya transacción impida iniciar otra explícitamente.
# @exception pydantic.ValidationError Si la proyección o los metadatos incumplen un DTO.
# @exception IndexError Si limit es cero, quedan filas y se intenta avanzar sin selección.
# @note No valida aquí el dominio de kind ni el rango de limit; presupone la fila
# SyncMeta existente. Los errores de snapshots y configuración se propagan.
# Abre la transacción sin hacer commit ni rollback; su cierre corresponde al llamador.
def read_page(session: Session, settings: Settings, scheduler, kind: str,
              cursor: str | None, limit: int) -> SyncPage:
    # BEGIN explícito: en sqlite3 legacy, un SELECT aislado no fija snapshot.
    session.execute(text("BEGIN"))
    meta = session.get(SyncMeta, 1)
    # params describe la configuración exportada; config es su huella y maximum el último seq del snapshot.
    params = parameters(settings, scheduler)
    config = _fingerprint(params)
    maximum = session.execute(text("SELECT COALESCE(MAX(seq),0) FROM sync_changes")).scalar_one()
    if cursor is None:
        if kind == "changes":
            raise HTTPException(400, {"code": "cursor_required", "bootstrap_required": True})
        # Bootstrap empieza desde cero y fija el máximo visible como corte histórico entre páginas.
        after, watermark = 0, maximum
    else:
        decoded = _decode(cursor, meta, config, kind, maximum)
        # Bootstrap conserva el corte firmado; changes toma como corte el máximo visible en esta transacción.
        after, watermark = decoded["after"], decoded["watermark"] if kind == "bootstrap" else maximum
    # Bootstrap elige la última revisión de cada entidad hasta watermark, incluidas las bajas.
    # Changes conserva todas las revisiones del intervalo para entregarlas en orden de seq.
    latest = """AND NOT EXISTS (SELECT 1 FROM sync_changes newer
        WHERE newer.entity=c.entity AND newer.entity_id=c.entity_id
        AND newer.seq>c.seq AND newer.seq<=:watermark)""" if kind == "bootstrap" else ""
    # after es exclusivo y seq ascendente fija el orden paginado; limit + 1 permite detectar otra página.
    rows = session.execute(text(f"""SELECT c.* FROM sync_changes c WHERE c.seq>:after
        AND c.seq<=:watermark {latest} ORDER BY c.seq LIMIT :limit"""),
        {"after": after, "watermark": watermark, "limit": limit + 1}).mappings().all()
    has_more = len(rows) > limit
    selected = rows[:limit]
    # Con más filas se avanza al último seq seleccionado; al agotar el intervalo se alcanza watermark.
    # La posición se calcula antes de filtrar tombstones, de modo que las bajas también hacen avanzar el cursor.
    position = selected[-1]["seq"] if has_more else watermark
    records = [project_record(row, settings) for row in selected]
    # Bootstrap omite las bajas del estado inicial; changes las entrega para retirar entidades del cliente.
    if kind == "bootstrap":
        records = [record for record in records if not record.deleted]
    generated_at = datetime.now(timezone.utc)
    day, reviews, new = daily_usage(session, settings, generated_at)
    # Al completar el intervalo, changes_cursor continúa después de watermark; con más páginas queda pendiente.
    # Los remanentes diarios usan el consumo del día local y se acotan a cero.
    return SyncPage(records=records, next_cursor=_encode(meta, config, kind, position, watermark if kind == "bootstrap" else None),
                    has_more=has_more, changes_cursor=_encode(meta, config, "changes", watermark) if not has_more else None,
                    parameters=params, generated_at=generated_at,
                    daily_usage={"local_date": day, "reviews_today": reviews, "new_answered_today": new,
                                 "daily_budget_remaining": max(0, settings.daily_question_budget - reviews),
                                 "new_budget_remaining": max(0, settings.new_questions_per_day - new)})
