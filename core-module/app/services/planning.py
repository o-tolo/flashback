## @file planning.py
# @brief Construye el plan diario con estado FSRS, cupos locales y reparto ponderado.
# @details Separa el cómputo del consumo canónico, la elegibilidad de preguntas y
# la selección determinista. Los instantes persistidos se comparan como UTC sin
# tzinfo; los límites diarios proceden de medianoches en la zona IANA del usuario,
# incluidos sus cambios de horario. Los pesos de grupo se combinan mediante
# fracciones exactas y un índice entero de eventos, sin recorrer el historial.
# @note Generar un plan no registra respuestas, no reserva cupos y no reprograma
# estados FSRS; los presupuestos cambian cuando se incorporan registros de repaso.
"""Plan diario reproducible: FSRS, cuotas reales y reparto por pesos sin inanición."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from fractions import Fraction
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Course, Question, QuestionState, ReviewGroup, ReviewLog
from .mcq import is_valid_mcq
from .questions import review_state_is_valid


## @brief Obtiene la fecha local y sus límites de consulta en UTC sin zona adjunta.
# @details Convierte now a ZoneInfo(timezone_name) para determinar day. Construye
# por separado la medianoche de day y la del día local siguiente, convierte ambas
# a UTC y elimina tzinfo para ajustarse al almacenamiento de ReviewLog.
# El intervalo resultante es [start, end): incluye el inicio y excluye el final.
# Al convertir cada medianoche se respetan los cambios de horario de verano
# (DST); un día local no tiene por qué durar 86400 segundos, por ejemplo 23 o 25 horas.
# @param now datetime de referencia, preferiblemente con zona; si no tiene tzinfo,
# astimezone lo interpreta en la zona local del proceso, sin asumir aquí UTC.
# @param timezone_name Nombre IANA válido de la zona del usuario, como Europe/Madrid.
# @return Tupla (day, start, end): fecha local y dos datetime que representan UTC
# sin tzinfo, aptos para filtrar reviewed_at con inicio inclusivo y fin exclusivo.
# @exception ZoneInfoNotFoundError Si no está disponible la zona IANA solicitada.
# @exception ValueError Si el nombre no es una clave válida para ZoneInfo.
# @exception OverflowError Si el día siguiente o una conversión excede el rango de datetime.
# @note No modifica now ni consulta la base de datos; devuelve nuevos objetos temporales.
def local_day_bounds(now, timezone_name):
    # tz conserva las reglas históricas de la zona; day es una fecha, no un instante UTC.
    tz = ZoneInfo(timezone_name)
    day = now.astimezone(tz).date()
    # Cada límite nace en su propia medianoche local: no se suman 24 horas al inicio UTC.
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    return day, start, end


## @brief Cuenta las respuestas del día local y las preguntas estrenadas ese día.
# @details Usa local_day_bounds para acotar reviewed_at al intervalo [start, end).
# reviews cuenta todas las filas de ReviewLog de ese día, aunque varias pertenezcan
# a la misma pregunta. firsts agrupa todo el historial por question_id y obtiene
# min(reviewed_at); new cuenta los mínimos que caen en el intervalo del día local.
# Así, una pregunta consume el cupo de nuevas una sola vez en su primera fecha de
# respuesta, mientras cada respuesta consume una unidad del presupuesto total.
# No se filtran cursos ni grupos: el consumo es global incluso para planes filtrados.
# @param session Sesión SQLAlchemy desde la que se consulta el historial canónico.
# @param settings Configuración con user_timezone, usada para delimitar el día de estudio.
# @param now datetime de referencia; se recomienda zona explícita para evitar depender
# de la zona del proceso al calcular el día local.
# @return Tupla (day, reviews, new), con una date local y dos contadores enteros
# no negativos; ambas consultas COUNT devuelven cero cuando no hay filas aplicables.
# @exception ZoneInfoNotFoundError Si la zona configurada no está disponible.
# @exception ValueError Si user_timezone no es una clave válida para ZoneInfo.
# @exception OverflowError Si los límites del día exceden el rango de datetime.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla alguna consulta al historial.
# @note No inserta repasos ni confirma transacciones; las consultas usan la sesión
# recibida y pueden provocar su autoflush si está habilitado. No ven la cola pendiente
# que todavía no haya sido incorporada al Core.
def daily_usage(session, settings, now):
    day, start, end = local_day_bounds(now, settings.user_timezone)
    # reviews mide filas de respuesta dentro del día, no preguntas distintas.
    reviews = session.scalar(select(func.count()).select_from(ReviewLog).where(
        ReviewLog.reviewed_at >= start, ReviewLog.reviewed_at < end))
    # firsts conserva el primer instante de cada pregunta en todo el historial,
    # antes de aplicar el filtro diario; new cuenta esas primeras respuestas.
    firsts = select(ReviewLog.question_id, func.min(ReviewLog.reviewed_at).label("first_at")).group_by(ReviewLog.question_id).subquery()
    new = session.scalar(select(func.count()).select_from(firsts).where(firsts.c.first_at >= start, firsts.c.first_at < end))
    return day, reviews, new


## @brief Identifica el grupo del evento situado en index dentro del reparto ponderado.
# @details Cada grupo produce un flujo infinito de tiempos virtuales k/peso para
# k = 1, 2, ...; la mezcla ordena esos eventos por tiempo y, en empates, por ID de grupo.
# index es una posición entera desde cero en esa mezcla, no un tiempo ni una cuota.
# exact convierte str(value) a Fraction, representando exactamente el texto decimal
# de cada peso; total suma esos racionales. No recupera precisión que el float de
# entrada ya hubiese perdido, pero el salto y las comparaciones posteriores son exactos.
# Para el tiempo virtual index/total, counts[g] = floor(index * peso[g] / total)
# cuenta los eventos de cada flujo no posteriores a ese tiempo. Su suma no supera
# index, por lo que se puede saltar ese prefijo sin rebasar el evento buscado.
# remaining = index - sum(counts) + 1 incluye el evento objetivo; cada paso elige
# el menor siguiente tiempo (counts[g] + 1)/peso[g] y desempata por el menor ID.
# Solo queda un número de pasos acotado por len(weights)+1, aun con índices grandes;
# el índice se conserva como entero de Python y no se aproxima mediante float.
# @param weights Diccionario no vacío de ID enteros a pesos finitos estrictamente
# positivos, expresados como magnitudes relativas sin unidades. El contrato exige
# esos valores; la función no implementa una validación previa de sus rangos.
# @param index Índice entero no negativo del evento global que se desea consultar.
# @return ID entero del grupo al que corresponde exactamente ese evento de la mezcla.
# @exception ValueError Si weights está vacío o Fraction no puede interpretar el
# texto de algún peso, por ejemplo una representación de NaN o infinito.
# @exception ZeroDivisionError Si un peso nulo o un total nulo provoca una división
# por cero al incumplirse el contrato de pesos estrictamente positivos.
# @note No modifica weights ni conserva un cursor entre llamadas; el mismo conjunto
# de pesos y el mismo índice reproducen el resultado sin recorrer eventos anteriores.
def weighted_group_at(weights: dict[int, float], index: int) -> int:
    """Enésimo evento de los streams k/peso, k=1,2,...; desempate por ID.

    Se saltan los eventos anteriores a index/suma_pesos mediante aritmética
    racional. Quedan como máximo len(weights)+1 pasos, incluso tras muchos días.
    """
    # exact conserva un racional por grupo a partir de su representación decimal.
    exact = {key: Fraction(str(value)) for key, value in weights.items()}
    # total fija la escala virtual; counts permite saltar el prefijo de cada flujo.
    total = sum(exact.values())
    counts = {key: int(index * value // total) for key, value in exact.items()}
    # remaining incluye la selección final; los empates del prefijo ya contado
    # no afectan al objetivo porque nunca se han saltado más de index eventos.
    remaining = index - sum(counts.values()) + 1
    for _ in range(remaining):
        # chosen compara (tiempo racional, ID), por lo que no depende del orden del dict.
        chosen = min(exact, key=lambda key: (Fraction(counts[key] + 1) / exact[key], key))
        counts[chosen] += 1
    return chosen


## @brief Vincula una pregunta elegible con su asignatura, estado y prioridad de recuerdo.
# @details Es la unidad interna que produce build_daily_plan y consume
# select_candidates. Las referencias ORM permanecen ligadas a la sesión de origen;
# is_new determina la fase de selección y retrievability ordena los repasos.
# @note La dataclass no valida el dominio ni copia o persiste las entidades que recibe.
@dataclass
class Candidate:
    ## @brief Entidad ORM de la pregunta activa y de tipo mcq que se puede seleccionar.
    # @details Aporta el contenido, course_id y el ID textual usado en el último
    # desempate; es una referencia a la entidad original, no una copia de DTO.
    question: Question
    ## @brief Asignatura ORM elegible a la que pertenece question.
    # @details Su review_group_id determina el flujo de reparto y su id permite
    # alternar asignaturas dentro del grupo antes de aplicar los desempates finales.
    course: Course
    ## @brief Estado ORM de memoria y vencimiento correspondiente a question.
    # @details build_daily_plan exige que sea válido y que el vencimiento permita
    # seleccionar la pregunta; su due se usa como segundo criterio de orden interno.
    state: QuestionState
    ## @brief Indica si la candidata pertenece a la fase de preguntas nuevas.
    # @details build_daily_plan exige state.state igual a new, state.reps igual a cero
    # y state.last_review igual a None; elegirla consume además el cupo de nuevas.
    is_new: bool
    ## @brief Probabilidad de recuerdo estimada, sin unidades, o None para una nueva.
    # @details FSRS la estima entre 0 y 1 desde estabilidad y días transcurridos;
    # un valor menor tiene prioridad. select_candidates sustituye None por 1
    # únicamente al construir su clave de ordenación, sin cambiar este campo.
    retrievability: float | None


## @brief Selecciona repasos y después nuevas con cupos, pesos y desempates reproducibles.
# @details Recorre candidates dos veces: primero los elementos is_new=False y
# después is_new=True. Cada fase construye pools por review_group_id; solo los
# grupos con candidatas restantes participan en weighted_group_at, y al vaciarse
# un grupo se retira su flujo. Se usa el índice absolute_slot + len(selected),
# conservando la posición global entre fases con los pesos activos en cada paso.
# last_course recuerda por grupo la última asignatura elegida en esta llamada,
# también al cambiar de fase. Cuando hay otra asignatura disponible, alternatives
# excluye la anterior; si no la hay, permite reutilizarla para no bloquear el grupo.
# Entre alternativas se minimiza la tupla (recuperabilidad, vencimiento, ID de curso,
# ID de pregunta): None en recuerdo equivale a 1 y due ausente a datetime.max.
# Se detiene al alcanzar budget o agotar candidatas; las nuevas requieren además
# new_budget positivo, que se decrementa solo en su fase. Los repasos tienen
# prioridad y pueden consumir todo el presupuesto antes de seleccionar nuevas.
# @param candidates Secuencia recorrible de nuevo, formada por Candidate con
# entidades y fechas UTC sin tzinfo coherentes; una nueva suele tener recuerdo None.
# @param groups Mapa de ID de grupo a objetos con weight finito y positivo; debe
# contener todos los review_group_id presentes en las candidatas. Esta función
# presupone que la habilitación de los grupos ya se filtró según el tipo de plan.
# @param budget Máximo entero no negativo de elementos de la lista devuelta,
# incluyendo tanto repasos como nuevas; cero produce una selección vacía.
# @param new_budget Máximo entero no negativo de nuevas seleccionables en esta llamada.
# @param absolute_slot Posición inicial entera no negativa en la mezcla de grupos;
# cada selección avanza una posición aunque cambie la fase o se vacíe un grupo.
# @return Lista ordenada de los objetos Candidate elegidos, con longitud como máximo
# budget y no más de new_budget nuevas, bajo el contrato de presupuestos no negativos.
# @exception KeyError Si falta en groups el grupo de alguna candidata que participa.
# @exception ValueError Si un peso activo no puede convertirse a Fraction.
# @exception ZeroDivisionError Si pesos nulos incumplen el contrato del reparto.
# @exception TypeError Si los vencimientos comparados mezclan fechas con y sin tzinfo.
# @note Modifica solo listas y contadores locales: no cambia candidates, groups ni
# las entidades ORM. El presupuesto de nuevas se reduce en la variable local y la
# lista devuelta conserva las referencias originales, sin registrar consumo real.
def select_candidates(candidates, groups, budget, new_budget, absolute_slot):
    # selected determina tanto el resultado como el avance del índice global.
    selected = []
    # last_course conserva la alternancia por grupo durante ambas fases.
    last_course = {}
    # is_new delimita dos fases ordenadas: las nuevas aprovechan la capacidad restante.
    for is_new in (False, True):
        # pools contiene listas nuevas; retirar una elegida no altera candidates.
        pools = {}
        for candidate in candidates:
            if candidate.is_new == is_new:
                pools.setdefault(candidate.course.review_group_id, []).append(candidate)
        while pools and len(selected) < budget and (not is_new or new_budget > 0):
            # group_id se recalcula con los pesos de los grupos aún disponibles.
            group_id = weighted_group_at({key: groups[key].weight for key in pools}, absolute_slot + len(selected))
            pool = pools[group_id]
            # pool es el grupo elegido; alternatives aplica la alternancia de asignaturas.
            alternatives = [c for c in pool if c.course.id != last_course.get(group_id)] or pool
            # chosen resuelve la prioridad de recuerdo y los desempates dentro del grupo;
            # datetime.max coloca los vencimientos ausentes al final si el recuerdo empata.
            chosen = min(alternatives, key=lambda c: (
                c.retrievability if c.retrievability is not None else 1,
                c.state.due or datetime.max, c.course.id, c.question.id))
            selected.append(chosen)
            pool.remove(chosen)
            last_course[group_id] = chosen.course.id
            if not pool:
                del pools[group_id]
            if is_new:
                new_budget -= 1
    return selected


## @brief Construye un plan diario filtrado sin consumir ni reservar presupuesto.
# @details Normaliza now a UTC: usa el reloj actual si falta y trata un datetime
# sin zona como UTC. Carga cursos y grupos, comprueba que todos los filtros explícitos
# existan y exige al menos un filtro para manual=True. Los filtros de asignatura
# y grupo se combinan por intersección; el modo manual permite grupos deshabilitados.
# eligible indexa los cursos admitidos. Solo considera preguntas active de tipo mcq
# con estado asociado por JOIN, contenido válido y estado de memoria válido.
# Descarta todo vencimiento futuro. Una candidata es nueva si su fase es new,
# reps es cero y last_review es None; las demás necesitan due definido y vencido.
# naive_now permite comparar con los instantes UTC sin tzinfo de la base de datos.
# elapsed mide días fraccionarios de 86400 segundos desde last_review, acotados a
# cero, y r usa scheduler.retrievability; para las nuevas se conserva r=None.
# daily_usage obtiene el consumo global del día local, incluso con filtros. budget
# y new_budget son los máximos configurados menos ese consumo, acotados a cero.
# select_candidates recibe min(limit, budget) y arranca en day.toordinal() + reviews:
# el ordinal local desplaza el reparto entre días y cada respuesta registrada avanza
# su posición. La selección prioriza repasos, reparte por pesos y resuelve los empates
# mediante alternancia de asignaturas, recuerdo, vencimiento e identificadores.
# @param session Sesión SQLAlchemy con cursos, grupos, preguntas, estados e historial;
# las fechas persistidas se esperan como instantes UTC sin tzinfo.
# @param settings Configuración con user_timezone, daily_question_budget,
# new_questions_per_day y los parámetros usados para validar contenido MCQ.
# @param scheduler Planificador que ofrece retrievability(stability, elapsed_days),
# una estimación de recuerdo a partir de estabilidad y tiempo transcurrido en días.
# @param now datetime opcional de referencia; None toma datetime.now(timezone.utc),
# una fecha sin tzinfo se interpreta como UTC y una fecha con zona se convierte a UTC.
# @param limit Máximo entero no negativo de candidatas en este plan, por defecto 100;
# se limita además por el presupuesto diario restante. No se valida su rango aquí.
# @param course_slugs Colección opcional de slugs existentes; None o una colección
# vacía no restringe asignaturas. Si group_ids también filtra, se aplican ambos criterios.
# @param group_ids Colección opcional de ID de grupos existentes; None o una colección
# vacía no restringe grupos. En modo automático sigue siendo necesario enabled=True.
# @param manual Si es True, permite grupos deshabilitados y exige una colección no
# vacía de course_slugs o group_ids; conserva los límites temporales y los cupos diarios.
# @return Diccionario con candidates (lista ordenada de Candidate), generated_at
# (datetime UTC con zona), local_date (date del usuario), timezone (nombre IANA),
# reviews_today y new_answered_today (contadores del día), daily_budget_remaining
# y new_budget_remaining (cupos previos a este plan, no negativos), y group_quotas
# (mapa de ID de grupo a número de candidatas elegidas; omite grupos sin seleccionadas).
# @exception LookupError Si algún slug de asignatura o ID de grupo solicitado no existe.
# @exception ValueError Si manual=True carece de filtros explícitos, la clave de zona
# no es válida o un peso activo no se puede interpretar como Fraction.
# @exception ZoneInfoNotFoundError Si no está disponible la zona IANA configurada.
# @exception OverflowError Si calcular los límites locales excede el rango de datetime.
# @exception KeyError Si una referencia a grupo no corresponde a un grupo cargado.
# @exception ZeroDivisionError Si un peso nulo incumple el contrato del reparto ponderado.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla una consulta de planificación o consumo.
# @note No invoca schedule, no inserta ReviewLog ni confirma transacciones. Las consultas
# pueden activar el autoflush de la sesión. Las candidatas conservan entidades ORM;
# repetir el plan con el mismo instante y estado conserva la selección y los cupos.
def build_daily_plan(session: Session, settings, scheduler, *, now=None, limit=100,
                     course_slugs=None, group_ids=None, manual=False):
    # now queda con zona UTC; naive_now se derivará solo para las comparaciones ORM.
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    # courses conserva el orden por ID; groups permite resolver pesos y habilitación.
    courses = list(session.scalars(select(Course).order_by(Course.id)))
    groups = {g.id: g for g in session.scalars(select(ReviewGroup))}
    if course_slugs and set(course_slugs) - {c.slug for c in courses}:
        raise LookupError("asignatura desconocida")
    if group_ids and set(group_ids) - groups.keys():
        raise LookupError("grupo desconocido")
    if manual and not (course_slugs or group_ids):
        raise ValueError("la selección manual exige asignaturas o grupos explícitos")
    # eligible combina ambos filtros y la habilitación automática antes de revisar preguntas.
    eligible = {c.id: c for c in courses if
                (not course_slugs or c.slug in course_slugs) and
                (not group_ids or c.review_group_id in group_ids) and
                (manual or groups[c.review_group_id].enabled)}
    # naive_now representa el mismo instante UTC con el formato temporal persistido.
    naive_now = now.replace(tzinfo=None)
    # candidates solo reúne preguntas con asignatura, contenido y estado admisibles.
    candidates = []
    for question, state in session.execute(select(Question, QuestionState).join(
        QuestionState, QuestionState.question_id == Question.id).where(Question.status == "active", Question.type == "mcq")):
        if question.course_id not in eligible or not is_valid_mcq(question.payload, settings):
            continue
        if not review_state_is_valid(state):
            continue
        if state.due is not None and state.due > naive_now:
            continue
        # is_new depende de los tres indicadores iniciales; las conocidas necesitan due vencido.
        is_new = state.state == "new" and state.reps == 0 and state.last_review is None
        if not is_new and (state.due is None or state.due > naive_now):
            continue
        # elapsed usa días de duración fija para la curva FSRS, independientes del día local
        # usado en los cupos; r solo se calcula para las preguntas ya conocidas.
        elapsed = max(0.0, (naive_now - state.last_review).total_seconds() / 86400) if state.last_review else 0.0
        r = None if is_new else scheduler.retrievability(state.stability, elapsed)
        candidates.append(Candidate(question, eligible[question.course_id], state, is_new, r))
    day, reviews, new = daily_usage(session, settings, now)
    # day es local; reviews cuenta respuestas y new cuenta primeras respuestas históricas.
    # Los remanentes son globales y nunca negativos, aunque el consumo supere el máximo.
    budget = max(0, settings.daily_question_budget - reviews)
    new_budget = max(0, settings.new_questions_per_day - new)
    # chosen respeta limit sin descontar sus elementos de los remanentes informados.
    chosen = select_candidates(candidates, groups, min(limit, budget), new_budget,
                               day.toordinal() + reviews)
    # group_quotas resume el resultado efectivo, sin prometer cuotas fijas de grupos vacíos.
    return {"candidates": chosen, "generated_at": now, "local_date": day,
            "timezone": settings.user_timezone, "reviews_today": reviews, "new_answered_today": new,
            "daily_budget_remaining": budget, "new_budget_remaining": new_budget,
            "group_quotas": dict(Counter(c.course.review_group_id for c in chosen))}
