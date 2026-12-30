## @file mobile_sync.py
# @brief Recupera snapshots históricos y cambios para la réplica móvil parcial.
# @details Proyecta las revisiones de sync_changes y firma los cursores con HMAC.
# Cada cursor vincula su posición al protocolo, epoch y configuración; el bootstrap
# conserva además el corte histórico entre páginas.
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

## @brief Identifica la versión del cursor móvil en el campo firmado v.
# @details Si difiere en un cursor con firma válida, exige otro bootstrap.
# Es independiente de scheduler.version.
PROTOCOL_VERSION = 1


## @brief Construye los parámetros publicados que vinculan el cursor a la configuración.
# @details Copia scheduler.w, o DEFAULT_WEIGHTS si falta w. Fija desired_retention
# a 0.9, selection_version a settings.selection_version y offline_rescheduling a False.
# @param settings Configuración con user_timezone, new_questions_per_day,
# daily_question_budget, daily_review_goal y distractors_shown.
# @param scheduler Planificador con version y, opcionalmente, pesos iterables en w.
# @return Diccionario con scheduler_version, weights, los ajustes de settings
# indicados y los valores fijos descritos, usado para calcular la huella.
def parameters(settings, scheduler, app_scheduler_version=None):
    return {"scheduler_version": scheduler.version, "weights": list(getattr(scheduler, "w", DEFAULT_WEIGHTS)),
            "desired_retention": 0.9, "user_timezone": settings.user_timezone,
            "new_questions_per_day": settings.new_questions_per_day,
            "daily_question_budget": settings.daily_question_budget,
            "daily_review_goal": settings.daily_review_goal,
            "distractors_shown": settings.distractors_shown,
            "selection_version": settings.selection_version,
            # C4: la app solo replanifica en local si comparte la versión del planificador del Core.
            "offline_rescheduling": app_scheduler_version == scheduler.version}


## @brief Calcula la huella SHA-256 de los parámetros de réplica.
# @details Serializa el JSON con claves ordenadas y listas en su orden original,
# y lo codifica en UTF-8 antes de calcular el resumen.
# @param params Parámetros serializables como JSON que condicionan la réplica.
# @return Cadena hexadecimal de 64 caracteres con el resumen SHA-256 del JSON.
# @exception TypeError Si hay valores no serializables o claves que no se pueden ordenar.
# @exception ValueError Si la serialización encuentra referencias circulares.
def _fingerprint(params):
    # offline_rescheduling depende del cliente que pregunta, no de la configuración del Core: no invalida cursores.
    stable = {key: value for key, value in params.items() if key != "offline_rescheduling"}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()


## @brief Serializa y firma la posición de una lectura de sincronización.
# @details Codifica v, epoch, config, kind, after y watermark como JSON compacto
# con claves ordenadas y Base64 URL sin relleno. Firma el cuerpo con HMAC-SHA256
# y meta.secret; la firma permite detectar cambios, pero el cuerpo sigue siendo legible.
# @param meta Metadatos SyncMeta con la época del almacén en epoch y la clave secret.
# @param config Huella de los parámetros publicados con la página.
# @param kind Tipo de lectura que el llamador desea vincular: bootstrap o changes.
# @param after Secuencia ya recorrida; la continuación leerá secuencias mayores.
# @param watermark Corte histórico del bootstrap; None por defecto para changes.
# @return Cursor textual formado por cuerpo Base64, un punto y firma hexadecimal.
# @exception TypeError Si algún campo del cuerpo no es serializable como JSON.
# @note Firma los valores recibidos sin validar sus rangos ni kind.
def _encode(meta, config, kind, after, watermark=None):
    data = {"v": PROTOCOL_VERSION, "epoch": meta.epoch, "config": config,
            "kind": kind, "after": after, "watermark": watermark}
    body = base64.urlsafe_b64encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


## @brief Comprueba la firma y el contexto del cursor y recupera sus posiciones.
# @details Exige el kind solicitado y un after de tipo int, sin aceptar bool,
# entre 0 y maximum. Para bootstrap exige también un watermark de tipo int
# entre after y maximum; para changes no comprueba watermark.
# @param cursor Cadena cuerpo.firma recibida del cliente.
# @param meta Metadatos actuales con secret para verificar y epoch para comparar.
# @param config Huella de configuración esperada para esta lectura.
# @param kind Tipo de lectura esperado; determina si se comprueba watermark.
# @param maximum Mayor secuencia visible en la transacción de lectura.
# @return Diccionario JSON decodificado con el contexto y las posiciones verificadas.
# @exception HTTPException 410 con cursor_obsolete si la firma es válida y cambia
# v, epoch o config; 400 con invalid_cursor ante errores capturados de formato,
# firma, codificación, campos o posiciones. Ambos incluyen bootstrap_required=True.
# @note No aplica caducidad temporal. Cambiar secret invalida la firma y produce 400.
def _decode(cursor, meta, config, kind, maximum):
    try:
        body, signature = cursor.split(".")
        # Comprobamos el HMAC antes de decodificar el cuerpo.
        if not hmac.compare_digest(signature, hmac.new(meta.secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        # Comparamos v, epoch y config con el contexto actual tras verificar la firma.
        if data["v"] != PROTOCOL_VERSION or data["epoch"] != meta.epoch or data["config"] != config:
            raise HTTPException(410, {"code": "cursor_obsolete", "bootstrap_required": True})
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
# @details Interpreta las cadenas con datetime.fromisoformat. Asigna UTC a las
# fechas sin zona, conservando su hora; convierte las fechas con zona al mismo instante UTC.
# @param value None, cadena ISO o datetime procedente del snapshot histórico.
# @return None si no hay fecha, o datetime con tzinfo UTC en los demás casos válidos.
# @exception ValueError Si una cadena no representa una fecha ISO aceptada.
# @exception AttributeError Si el valor no textual carece de la interfaz datetime usada.
def _utc(value):
    if value is None:
        return None
    instant = datetime.fromisoformat(value) if isinstance(value, str) else value
    return instant.replace(tzinfo=timezone.utc) if instant.tzinfo is None else instant.astimezone(timezone.utc)


## @brief Convierte una revisión histórica en un registro móvil completo o una baja.
# @details Marca como baja una operación delete o un payload nulo. Para question
# exige status=active, type=mcq, estado válido según review_state_is_valid y contenido
# admitido por is_valid_mcq. Normaliza a UTC state.due y state.last_review en preguntas
# admitidas, o created_at y updated_at en las demás entidades vivas.
# @param row Mapping de sync_changes con payload, operation, entity, entity_id y seq.
# @param settings Configuración usada por el filtro del contenido de opción múltiple.
# @return SyncRecord con deleted=True y data=None para una baja, o con el snapshot
# completo convertido al DTO correspondiente para una entidad admitida.
# @exception json.JSONDecodeError Si el payload textual no contiene JSON válido.
# @exception KeyError Si faltan claves que la proyección necesita leer.
# @exception TypeError Si la estructura o los tipos del snapshot impiden aplicar sus filtros.
# @exception ValueError Si una fecha textual no se puede interpretar como ISO.
# @exception pydantic.ValidationError Si el registro proyectado incumple el esquema del DTO.
# @note Si payload ya es un diccionario, modifica sus fechas en memoria,
# incluidas las del estado anidado. Los snapshots mal estructurados pueden producir errores.
def project_record(row, settings: Settings) -> SyncRecord:
    # Recuperamos el snapshot de la entidad en seq, sin consultar su estado actual.
    data = row["payload"]
    if isinstance(data, str):
        data = json.loads(data)
    deleted = row["operation"] == "delete" or data is None
    if not deleted and row["entity"] == "question":
        # Marcamos como bajas las preguntas que incumplen los filtros móviles.
        deleted = (data["status"] != "active" or data["type"] != "mcq" or not review_state_is_valid(data["state"])
                   or not is_valid_mcq(data["payload"], settings))
        if not deleted:
            data["state"]["due"] = _utc(data["state"]["due"])
            data["state"]["last_review"] = _utc(data["state"]["last_review"])
            data["state"]["unlocked_at"] = _utc(data["state"].get("unlocked_at"))
    elif not deleted:
        for key in ("created_at", "updated_at"):
            data[key] = _utc(data[key])
    # Conservamos entity, entity_id y seq también en las bajas, con data=None.
    return SyncRecord(entity=row["entity"], id=row["entity_id"], revision=row["seq"],
                      deleted=deleted, data=None if deleted else data)


## @brief Recupera una página consistente del bootstrap o de los cambios de la réplica.
# @details Consulta after < seq <= watermark en orden ascendente. El bootstrap
# conserva el corte firmado entre páginas y selecciona la última revisión de cada
# entidad hasta ese corte; changes entrega todas las revisiones hasta el máximo
# visible de cada llamada. Proyecta los payload históricos de las filas seleccionadas.
# next_cursor continúa la misma lectura; changes_cursor es None mientras quedan
# filas y, al terminar, permite leer changes después de watermark.
# @param session Sesión con SyncMeta de id=1, apta para ejecutar BEGIN explícito.
# @param settings Configuración de parámetros, filtro MCQ y consumo del día local.
# @param scheduler Planificador que aporta la versión y los pesos publicados.
# @param kind bootstrap para el estado al corte o changes para las revisiones sucesivas.
# @param cursor Cursor firmado de continuación, o None al iniciar un bootstrap.
# @param limit Número positivo de filas históricas por página, antes del filtro de bajas.
# @return SyncPage con registros, cursores, has_more, parámetros, generated_at en UTC
# y consumo del día local. Los cupos restantes se acotan a cero y no descuentan la página.
# records puede estar vacío aunque has_more sea True si el bootstrap solo selecciona bajas.
# @exception HTTPException Con estado 400 si changes carece de cursor o el cursor
# es inválido; con estado 410 si su firma es válida y su contexto está obsoleto.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla BEGIN o alguna lectura SQL,
# incluida una sesión cuya transacción impida iniciar otra explícitamente.
# @exception pydantic.ValidationError Si la proyección o los metadatos incumplen un DTO.
# @exception IndexError Si limit es cero, quedan filas y se intenta avanzar sin selección.
# @note Presupone kind y limit válidos y la fila SyncMeta existente; propaga los
# errores de snapshots y configuración. El llamador debe cerrar la transacción abierta.
def read_page(session: Session, settings: Settings, scheduler, kind: str,
              cursor: str | None, limit: int, app_scheduler_version: str | None = None) -> SyncPage:
    # Fijamos el snapshot con BEGIN; en sqlite3 legacy un SELECT aislado no basta.
    session.execute(text("BEGIN"))
    meta = session.get(SyncMeta, 1)
    # Calculamos config a partir de los parámetros publicados en la página.
    params = parameters(settings, scheduler, app_scheduler_version)
    config = _fingerprint(params)
    # Recuperamos el mayor seq visible, o cero si todavía no hay cambios.
    maximum = session.execute(text("SELECT COALESCE(MAX(seq),0) FROM sync_changes")).scalar_one()
    if cursor is None:
        if kind == "changes":
            raise HTTPException(400, {"code": "cursor_required", "bootstrap_required": True})
        # Iniciamos el bootstrap en cero y fijamos maximum como corte histórico.
        after, watermark = 0, maximum
    else:
        decoded = _decode(cursor, meta, config, kind, maximum)
        # Conservamos el corte del bootstrap o usamos maximum para changes.
        after, watermark = decoded["after"], decoded["watermark"] if kind == "bootstrap" else maximum
    # Limitamos el bootstrap a la última revisión de cada entidad hasta watermark, incluidas las bajas.
    latest = """AND NOT EXISTS (SELECT 1 FROM sync_changes newer
        WHERE newer.entity=c.entity AND newer.entity_id=c.entity_id
        AND newer.seq>c.seq AND newer.seq<=:watermark)""" if kind == "bootstrap" else ""
    # Leemos una fila adicional a limit para detectar si queda otra página.
    rows = session.execute(text(f"""SELECT c.* FROM sync_changes c WHERE c.seq>:after
        AND c.seq<=:watermark {latest} ORDER BY c.seq LIMIT :limit"""),
        {"after": after, "watermark": watermark, "limit": limit + 1}).mappings().all()
    has_more = len(rows) > limit
    selected = rows[:limit]
    # Avanzamos al último seq seleccionado si quedan filas, o a watermark al agotar el intervalo.
    position = selected[-1]["seq"] if has_more else watermark
    records = [project_record(row, settings) for row in selected]
    # Omitimos las bajas del bootstrap después de avanzar el cursor; changes las conserva.
    if kind == "bootstrap":
        records = [record for record in records if not record.deleted]
    generated_at = datetime.now(timezone.utc)
    day, reviews, new = daily_usage(session, settings, generated_at)
    return SyncPage(records=records, next_cursor=_encode(meta, config, kind, position, watermark if kind == "bootstrap" else None),
                    has_more=has_more, changes_cursor=_encode(meta, config, "changes", watermark) if not has_more else None,
                    parameters=params, generated_at=generated_at,
                    daily_usage={"local_date": day, "reviews_today": reviews, "new_answered_today": new,
                                 "daily_budget_remaining": max(0, settings.daily_question_budget - reviews),
                                 "new_budget_remaining": max(0, settings.new_questions_per_day - new)})
