## @file planning.py
# @brief Construye el plan diario con estado FSRS, cupos locales y reparto por pesos.
# @details Cuenta el consumo de ReviewLog, filtra preguntas elegibles y selecciona
# candidatas con un orden reproducible. Compara las fechas persistidas como UTC sin tzinfo.
# @note Generar un plan no registra respuestas, reserva cupos ni reprograma estados FSRS.
"""Plan diario reproducible: FSRS, cuotas reales y reparto por pesos sin inanición."""

import hashlib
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


## @brief Calcula la fecha local y sus límites de consulta en UTC sin tzinfo.
# @details Respeta los cambios de horario de la zona IANA: un día local puede durar
# 23 o 25 horas en lugar de 86400 segundos.
# @param now datetime de referencia, preferiblemente con zona; si no tiene tzinfo,
# astimezone lo interpreta en la zona local del proceso, sin asumir aquí UTC.
# @param timezone_name Nombre IANA válido de la zona del usuario, como Europe/Madrid.
# @return Tupla (day, start, end): fecha local y dos datetime UTC sin tzinfo para
# filtrar reviewed_at en [start, end), con inicio inclusivo y fin exclusivo.
# @exception ZoneInfoNotFoundError Si no está disponible la zona IANA solicitada.
# @exception ValueError Si el nombre no es una clave válida para ZoneInfo.
# @exception OverflowError Si el día siguiente o una conversión excede el rango de datetime.
def local_day_bounds(now, timezone_name):
    # Obtenemos day en la zona del usuario.
    tz = ZoneInfo(timezone_name)
    day = now.astimezone(tz).date()
    # Convertimos cada medianoche local a UTC por separado para respetar los cambios de horario.
    start = datetime.combine(day, time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)
    return day, start, end


## @brief Cuenta las respuestas y las primeras respuestas por pregunta del día local.
# @details Cada respuesta consume una unidad del presupuesto total; cada pregunta
# consume el cupo de nuevas solo el día de su primera respuesta histórica.
# El consumo es global, también para planes filtrados por asignatura o grupo.
# @param session Sesión SQLAlchemy desde la que se consulta el historial canónico.
# @param settings Configuración con user_timezone, usada para delimitar el día de estudio.
# @param now datetime de referencia; se recomienda zona explícita para evitar depender
# de la zona del proceso al calcular el día local.
# @return Tupla (day, reviews, new): fecha local, número de respuestas y número de
# preguntas respondidas por primera vez ese día; los contadores valen cero si no hay filas.
# @exception ZoneInfoNotFoundError Si la zona configurada no está disponible.
# @exception ValueError Si user_timezone no es una clave válida para ZoneInfo.
# @exception OverflowError Si los límites del día exceden el rango de datetime.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla alguna consulta al historial.
# @note Consulta ReviewLog en la sesión recibida, con su autoflush si está habilitado.
# Excluye la cola pendiente que aún no se haya incorporado al Core.
def daily_usage(session, settings, now):
    day, start, end = local_day_bounds(now, settings.user_timezone)
    # Contamos en reviews todas las respuestas de [start, end), incluidas las repetidas.
    reviews = session.scalar(select(func.count()).select_from(ReviewLog).where(
        ReviewLog.reviewed_at >= start, ReviewLog.reviewed_at < end))
    # Recuperamos en firsts el menor reviewed_at de cada question_id en todo el historial.
    firsts = select(ReviewLog.question_id, func.min(ReviewLog.reviewed_at).label("first_at")).group_by(ReviewLog.question_id).subquery()
    # Contamos en new los primeros instantes que caen dentro del día local.
    new = session.scalar(select(func.count()).select_from(firsts).where(firsts.c.first_at >= start, firsts.c.first_at < end))
    return day, reviews, new


## @brief Recupera el grupo del evento situado en index dentro del reparto por pesos.
# @details Mezcla los tiempos virtuales k/peso de cada grupo, para k = 1, 2, ...,
# y desempata por el menor ID. Salta un prefijo mediante Fraction y conserva index
# como entero; quedan como máximo len(weights)+1 selecciones, incluso con índices grandes.
# @param weights Diccionario no vacío de ID enteros a pesos relativos sin unidades,
# finitos y estrictamente positivos. Presupone estos valores sin validar sus rangos.
# @param index Posición entera no negativa del evento en la mezcla, contada desde cero.
# @return ID entero del grupo al que corresponde el evento solicitado.
# @exception ValueError Si weights está vacío o Fraction no puede interpretar el
# texto de algún peso, por ejemplo una representación de NaN o infinito.
# @exception ZeroDivisionError Si un peso nulo o un total nulo provoca una división
# por cero al incumplirse el contrato de pesos estrictamente positivos.
def weighted_group_at(weights: dict[int, float], index: int) -> int:
    """Enésimo evento de los streams k/peso, k=1,2,...; desempate por ID.

    Se saltan los eventos anteriores a index/suma_pesos mediante aritmética
    racional. Quedan como máximo len(weights)+1 pasos, incluso tras muchos días.
    """
    # Convertimos str(value) a racionales en exact, sin recuperar precisión perdida en el float.
    exact = {key: Fraction(str(value)) for key, value in weights.items()}
    # Sumamos los pesos en total para fijar la escala del tiempo virtual.
    total = sum(exact.values())
    # Saltamos counts[g] = floor(index * exact[g] / total) eventos por grupo, sin rebasar index en total.
    counts = {key: int(index * value // total) for key, value in exact.items()}
    # Incluimos el evento objetivo en los remaining pasos: index - sum(counts.values()) + 1.
    remaining = index - sum(counts.values()) + 1
    for _ in range(remaining):
        # Elegimos el menor tiempo siguiente, (counts[key] + 1) / exact[key], y desempatamos por ID.
        chosen = min(exact, key=lambda key: (Fraction(counts[key] + 1) / exact[key], key))
        counts[chosen] += 1
    return chosen


## @brief Versión de selección que añade el enfriamiento de 24 h sobre el grafo de v3.
SELECTION_V4 = "weighted-finish-v4"
## @brief Versiones que aplican el bloqueo por prerrequisitos y la propagación del fallo (GRAFO.md §8).
GRAPH_SELECTIONS = ("weighted-finish-v3", SELECTION_V4)
## @brief Tiempo mínimo entre dos respuestas de la misma pregunta antes de que vuelva a salir con prioridad normal (v4).
# @details Un acierto ya se programa a ≥ 1 día; el enfriamiento afecta sobre todo a los fallos (FSRS los vuelve a vencer a los
# 10 minutos) y a los padres vencidos por propagación. Es una ventana deslizante desde `last_review`, no un día natural.
COOLDOWN = timedelta(hours=24)


## @brief Datos mínimos de una pregunta publicada para decidir su bloqueo y la propagación del fallo (weighted-finish-v3).
# @details Es la misma información que recibe la app en el feed (`prerequisite_question_ids`, `unlocked_at`, `last_correct`,
# `last_review`), de modo que Core y móvil aplican las reglas sobre los mismos datos y el mismo algoritmo.
@dataclass
class Gate:
    id: str
    ## @brief True si es una pregunta nueva: state=new, reps=0 y sin last_review.
    is_new: bool
    ## @brief Último repaso canónico (o provisional) de la pregunta, o None.
    last_review: datetime | None
    ## @brief Primer acierto, o None. Es monótono: una vez fijado no se vuelve a bloquear.
    unlocked_at: datetime | None
    ## @brief Resultado de la última respuesta, o None si no hay.
    last_correct: bool | None
    ## @brief Ids de las preguntas activas de las que depende (ya aplanados por el Core).
    prerequisites: list[str]


## @brief Preguntas NUEVAS bloqueadas: alguna de sus preguntas prerrequisito aún no se ha acertado nunca (GRAFO.md §8.1).
# @details Solo afecta a las nuevas: una pregunta ya contestada estuvo desbloqueada. Un prerrequisito que no está entre las
# preguntas publicadas (retirada, suspendida o ausente de la réplica) no bloquea.
# @param gates Mapa id → Gate de todas las preguntas publicadas.
# @return Conjunto de ids bloqueados.
def blocked_new(gates: dict[str, Gate]) -> set[str]:
    return {g.id for g in gates.values()
            if g.is_new and any(p in gates and gates[p].unlocked_at is None for p in g.prerequisites)}


## @brief Padres inmediatos que se consideran vencidos porque su hijo falló después de repasarlos (GRAFO.md §8.4).
# @details Un hijo cuya última respuesta fue incorrecta marca como vencido a cada uno de sus prerrequisitos (solo el inmediato,
# nunca abuelos) mientras el padre no se haya repasado después: `padre.last_review` ausente o anterior a `hijo.last_review`.
# Un padre nuevo no cuenta (no se ha estrenado) y FSRS no cambia: solo se vuelve elegible aunque su `due` sea futuro.
# @param gates Mapa id → Gate de todas las preguntas publicadas.
# @return Conjunto de ids de padres vencidos por propagación.
def failure_due(gates: dict[str, Gate]) -> set[str]:
    due = set()
    for child in gates.values():
        if child.last_correct is not False or child.last_review is None:
            continue
        for parent_id in child.prerequisites:
            parent = gates.get(parent_id)
            if parent is not None and not parent.is_new and (parent.last_review is None or child.last_review > parent.last_review):
                due.add(parent_id)
    return due


## @brief Agrupa una pregunta elegible con su asignatura, estado y prioridad de recuerdo.
# @details build_daily_plan crea estas candidatas y select_candidates las ordena.
# @note Conserva referencias ORM de la sesión de origen sin validar ni copiar las entidades.
@dataclass
class Candidate:
    ## @brief Conserva la pregunta ORM activa de tipo mcq; su ID textual resuelve el último desempate.
    question: Question
    ## @brief Conserva la asignatura ORM; review_group_id fija el grupo e id guía la alternancia.
    course: Course
    ## @brief Conserva el estado ORM de la pregunta; due ordena los empates de recuerdo.
    state: QuestionState
    ## @brief Indica si la candidata entra en la fase de nuevas y consume también ese cupo.
    is_new: bool
    ## @brief Guarda la probabilidad de recuerdo estimada (0 a 1, sin unidades), o None para una nueva.
    # @details Un valor menor tiene prioridad; select_candidates trata None como 1 al ordenar.
    retrievability: float | None
    ## @brief Instante (UTC sin tzinfo) del último repaso; en v4 decide si la pregunta está enfriada. None si no se ha repasado.
    last_review: datetime | None = None


## @brief Calcula la clave de desempate de una candidata según la versión de selección.
# @details v2 usa el SHA-256 hexadecimal del UUID textual (UTF-8), que mezcla asignaturas sin
# depender de ningún ID de curso; v1 conserva course.id. En ambos casos question.id es el último desempate.
# @param candidate Candidata cuyo desempate se calcula.
# @param selection_version weighted-finish-v1 o posterior (v2, v3 y v4 comparten desempate).
# @return Tupla comparable que sigue a (recuerdo, due) en el orden de selección.
def tiebreak_key(candidate, selection_version):
    if selection_version == "weighted-finish-v1":
        return (candidate.course.id, candidate.question.id)
    return (hashlib.sha256(candidate.question.id.encode("utf-8")).hexdigest(), candidate.question.id)


## @brief Indica si una candidata está enfriada: se repasó hace menos de COOLDOWN (solo v4; las nuevas nunca lo están).
# @param candidate Candidata a comprobar.
# @param now Instante de referencia, UTC sin tzinfo, como `last_review`.
# @return True si no es nueva y su último repaso es posterior a now - COOLDOWN.
def is_cooled(candidate, now):
    return not candidate.is_new and candidate.last_review is not None and now - candidate.last_review < COOLDOWN


## @brief Selecciona repasos y después nuevas con cupos, pesos y desempates reproducibles.
# @details Reparte cada fase entre los grupos con candidatas restantes usando
# weighted_group_at en absolute_slot + len(selected). Conserva la posición global
# y la alternancia de asignaturas entre fases; retira los grupos que se vacían.
# Los repasos pueden consumir todo budget antes de llegar a las nuevas.
# En weighted-finish-v4 hay una tercera fase: las candidatas enfriadas (repasadas hace menos de COOLDOWN) no compiten con
# los repasos ni con las nuevas, solo rellenan lo que queda de budget; dentro de cada grupo salen de la repasada hace más
# tiempo a la más reciente (el reparto entre grupos sigue los pesos, como en las demás fases).
# @param candidates Colección de Candidate recorrible dos veces, con fechas UTC sin tzinfo.
# @param groups Mapa que contiene todos los review_group_id de las candidatas y sus
# objetos con weight finito y positivo; la habilitación debe estar filtrada previamente.
# @param budget Máximo entero no negativo de candidatas, entre repasos y nuevas.
# @param new_budget Máximo entero no negativo de nuevas seleccionables en esta llamada.
# @param absolute_slot Posición inicial entera no negativa en la mezcla de grupos.
# @param selection_version Versión del algoritmo; fija el último desempate (véase tiebreak_key) y, en v4, el enfriamiento.
# @param now Instante de referencia UTC sin tzinfo; obligatorio en v4 para calcular el enfriamiento, ignorado en v1–v3.
# @return Lista ordenada de Candidate, con hasta budget elementos y hasta new_budget
# nuevas; budget=0 devuelve una lista vacía.
# @exception KeyError Si falta en groups el grupo de alguna candidata que participa.
# @exception ValueError Si un peso activo no puede convertirse a Fraction o si v4 se invoca sin now.
# @exception ZeroDivisionError Si pesos nulos incumplen el contrato del reparto.
# @exception TypeError Si los vencimientos comparados mezclan fechas con y sin tzinfo.
# @note Devuelve las referencias originales sin modificar las entidades ni registrar consumo.
def select_candidates(candidates, groups, budget, new_budget, absolute_slot,
                      selection_version="weighted-finish-v2", now=None):
    cooling = selection_version == SELECTION_V4
    if cooling and now is None:
        raise ValueError("weighted-finish-v4 necesita now para calcular el enfriamiento")
    cooled = {c.question.id for c in candidates if cooling and is_cooled(c, now)}
    selected = []
    # Recordamos en last_course la última asignatura de cada grupo durante todas las fases.
    last_course = {}
    for phase in (("review", "new", "cooled") if cooling else ("review", "new")):
        is_new = phase == "new"
        # Agrupamos en pools las candidatas de esta fase por review_group_id.
        pools = {}
        for candidate in candidates:
            in_phase = (candidate.question.id in cooled) if phase == "cooled" else (
                candidate.is_new == is_new and candidate.question.id not in cooled)
            if in_phase:
                pools.setdefault(candidate.course.review_group_id, []).append(candidate)
        while pools and len(selected) < budget and (not is_new or new_budget > 0):
            # Elegimos group_id con los pesos de los grupos aún disponibles.
            group_id = weighted_group_at({key: groups[key].weight for key in pools}, absolute_slot + len(selected))
            pool = pools[group_id]
            # Excluimos la última asignatura si quedan alternativas; si no, reutilizamos pool.
            alternatives = [c for c in pool if c.course.id != last_course.get(group_id)] or pool
            if phase == "cooled":
                # Dentro del grupo, las enfriadas salen de la repasada hace más tiempo a la más reciente; a igualdad, desempate de la versión.
                chosen = min(alternatives, key=lambda c: (c.last_review, *tiebreak_key(c, selection_version)))
            else:
                # Ordenamos por recuerdo, due y desempate de la versión (v2+: hash del UUID).
                # Tratamos el recuerdo None como 1 y due ausente como datetime.max.
                chosen = min(alternatives, key=lambda c: (
                    c.retrievability if c.retrievability is not None else 1,
                    c.state.due or datetime.max, *tiebreak_key(c, selection_version)))
            selected.append(chosen)
            pool.remove(chosen)
            last_course[group_id] = chosen.course.id
            if not pool:
                del pools[group_id]
            if is_new:
                new_budget -= 1
    return selected


## @brief Construye un plan diario filtrado con los cupos que aún quedan disponibles.
# @details Admite preguntas active de tipo mcq con estado asociado, contenido y estado
# válidos, y sin vencimiento futuro. Considera nueva una pregunta con state.state=new,
# reps=0 y last_review=None; las demás necesitan due definido y vencido.
# Calcula el consumo global del día local aunque haya filtros y limita la selección
# a min(limit, budget). El reparto arranca en day.toordinal() + reviews para variar
# entre días y avanzar con cada respuesta registrada; prioriza repasos antes que nuevas.
# @param session Sesión SQLAlchemy con entidades e historial; espera fechas UTC sin tzinfo.
# @param settings Configuración con user_timezone, daily_question_budget,
# new_questions_per_day y los parámetros usados para validar contenido MCQ.
# @param scheduler Planificador con retrievability(stability, elapsed_days) para estimar el recuerdo.
# @param now datetime opcional; None usa el reloj actual, sin tzinfo se interpreta como
# UTC y con zona se convierte a UTC.
# @param limit Máximo entero no negativo de candidatas, por defecto 100; no se valida su rango.
# @param course_slugs Colección opcional de slugs existentes; None o vacía no restringe
# asignaturas. Si hay group_ids, aplica la intersección de ambos filtros.
# @param group_ids Colección opcional de ID existentes; None o vacía no restringe grupos.
# @param manual Permite grupos deshabilitados si es True y exige course_slugs o group_ids
# no vacío. Si es False, exige enabled=True; ambos modos conservan vencimientos y cupos.
# @return Diccionario con candidates ordenadas, generated_at en UTC con zona,
# local_date y timezone del usuario, reviews_today y new_answered_today, y los cupos
# daily_budget_remaining y new_budget_remaining previos a la selección, acotados a cero.
# group_quotas cuenta las elegidas por ID de grupo y omite grupos sin seleccionadas.
# @exception LookupError Si algún slug de asignatura o ID de grupo solicitado no existe.
# @exception ValueError Si manual=True carece de filtros explícitos, la clave de zona
# no es válida o un peso activo no se puede interpretar como Fraction.
# @exception ZoneInfoNotFoundError Si no está disponible la zona IANA configurada.
# @exception OverflowError Si calcular los límites locales excede el rango de datetime.
# @exception KeyError Si una referencia a grupo no corresponde a un grupo cargado.
# @exception ZeroDivisionError Si un peso nulo incumple el contrato del reparto ponderado.
# @exception sqlalchemy.exc.SQLAlchemyError Si falla una consulta de planificación o consumo.
# @note Conserva las entidades ORM sin reservar cupos, insertar ReviewLog ni invocar
# schedule. Las consultas pueden activar autoflush; el mismo instante y estado
# reproducen la selección y los cupos.
def build_daily_plan(session: Session, settings, scheduler, *, now=None, limit=100,
                     course_slugs=None, group_ids=None, manual=False):
    # Normalizamos now a UTC e interpretamos las fechas sin zona como UTC.
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    # Cargamos las asignaturas por ID y los grupos para comprobar los filtros.
    courses = list(session.scalars(select(Course).order_by(Course.id)))
    groups = {g.id: g for g in session.scalars(select(ReviewGroup))}
    if course_slugs and set(course_slugs) - {c.slug for c in courses}:
        raise LookupError("asignatura desconocida")
    if group_ids and set(group_ids) - groups.keys():
        raise LookupError("grupo desconocido")
    if manual and not (course_slugs or group_ids):
        raise ValueError("la selección manual exige asignaturas o grupos explícitos")
    # Combinamos los filtros y la habilitación automática en eligible.
    eligible = {c.id: c for c in courses if
                (not course_slugs or c.slug in course_slugs) and
                (not group_ids or c.review_group_id in group_ids) and
                (manual or groups[c.review_group_id].enabled)}
    # Quitamos tzinfo en naive_now para comparar con las fechas UTC persistidas.
    naive_now = now.replace(tzinfo=None)
    # Reunimos las preguntas publicables (contenido y estado válidos) de todas las asignaturas: el bloqueo y la propagación
    # del fallo (v3) dependen de preguntas que pueden ser de otra asignatura o de un grupo deshabilitado.
    published = []
    for question, state in session.execute(select(Question, QuestionState).join(
        QuestionState, QuestionState.question_id == Question.id).where(Question.status == "active", Question.type == "mcq")):
        if is_valid_mcq(question.payload, settings) and review_state_is_valid(state):
            published.append((question, state, state.state == "new" and state.reps == 0 and state.last_review is None))
    blocked, propagated = set(), set()
    if settings.selection_version in GRAPH_SELECTIONS:
        gates = {q.id: Gate(q.id, new, s.last_review, s.unlocked_at, s.last_correct, list(q.prerequisites or []))
                 for q, s, new in published}
        blocked, propagated = blocked_new(gates), failure_due(gates)
    # Filtramos por curso, bloqueo y vencimiento las que pueden seleccionarse.
    candidates = []
    for question, state, is_new in published:
        if question.course_id not in eligible or question.id in blocked:
            continue
        # Un padre vencido por propagación del fallo es elegible aunque su due sea futuro; una nueva con due futuro no.
        if state.due is not None and state.due > naive_now and (is_new or question.id not in propagated):
            continue
        if not is_new and state.due is None:
            continue
        # Calculamos elapsed desde last_review en días de 86400 segundos, con mínimo cero.
        elapsed = max(0.0, (naive_now - state.last_review).total_seconds() / 86400) if state.last_review else 0.0
        # Estimamos r solo para las conocidas; las nuevas conservan None.
        r = None if is_new else scheduler.retrievability(state.stability, elapsed)
        candidates.append(Candidate(question, eligible[question.course_id], state, is_new, r, state.last_review))
    day, reviews, new = daily_usage(session, settings, now)
    # Restamos el consumo global a ambos cupos y acotamos los remanentes a cero.
    budget = max(0, settings.daily_question_budget - reviews)
    new_budget = max(0, settings.new_questions_per_day - new)
    chosen = select_candidates(candidates, groups, min(limit, budget), new_budget,
                               day.toordinal() + reviews, settings.selection_version, naive_now)
    return {"candidates": chosen, "generated_at": now, "local_date": day,
            "timezone": settings.user_timezone, "reviews_today": reviews, "new_answered_today": new,
            "daily_budget_remaining": budget, "new_budget_remaining": new_budget,
            "group_quotas": dict(Counter(c.course.review_group_id for c in chosen))}
