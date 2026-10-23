## @file fsrs.py
# @brief Evaluador FSRS-5 propio con pesos caracterizados, curva de olvido y transiciones reproducibles.

"""FSRS-5 implementado en el repositorio (decisión 24). Sin paquetes de caja negra.

Fórmulas públicas (fsrs4anki / open-spaced-repetition). Pesos por defecto FSRS-5
(19 parámetros); tunables al instanciar. w17/w18 gobiernan el repaso intradía
(estados learning/relearning).
"""

import math
from datetime import datetime, timedelta

from .base import CardState

## @brief Exponente de la curva de olvido propia; -0.5 controla la caída de recuerdo con el tiempo.
DECAY = -0.5
## @brief Escala de la curva derivada de una retención del 90 %; equivale a 19/81 para DECAY=-0.5.
FACTOR = 0.9 ** (1 / DECAY) - 1  # 19/81
## @brief Probabilidad objetivo, 0.9, usada al convertir estabilidad en intervalo teórico.
DESIRED_RETENTION = 0.9

## @brief Los 19 coeficientes versionados: w0–w3 inicio, w4–w7 dificultad, w8–w16 largo plazo y w17–w18 corto
# plazo.
DEFAULT_WEIGHTS = (
    0.2121, 1.2931, 2.3065, 8.2956,  # w0-w3: estabilidad inicial por rating
    6.4133, 0.8334,                  # w4, w5: dificultad inicial
    3.0194, 0.001,                   # w6, w7: transición de dificultad
    1.8722, 0.1666, 0.796,           # w8-w10: estabilidad tras acierto
    1.4835, 0.0614, 0.2629, 1.6483,  # w11-w14: estabilidad tras fallo
    0.6014, 1.8729,                  # w15 (Hard), w16 (Easy)
    0.5425, 0.0912,                  # w17, w18: repaso intradía
)

## @brief Mínimo de un día para el vencimiento después de un acierto.
MIN_INTERVAL_DAYS = 1
# Un acierto programa al menos un día; AGAIN_DELAY reserva un repaso breve tras fallar, incluso en preguntas nuevas.
## @brief Demora de diez minutos para respuestas again en learning o relearning.
AGAIN_DELAY = timedelta(minutes=10)


## @brief Limita un valor al intervalo cerrado configurado.
# @details Aplica primero el mínimo y después el máximo; se utiliza para mantener la dificultad FSRS en 1–10.
# @param x Valor numérico que debe acotarse.
# @param lo Límite inferior incluido.
# @param hi Límite superior incluido.
# @return Valor recortado a [lo, hi].
def clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


## @brief Implementa la autoridad determinista de memoria de Bitácora.
# @details El Core persiste su versión con cada log y usa este mismo evaluador para replay y recuperabilidad;
# las fórmulas se conservan como comportamiento caracterizado.
class FSRSScheduler:
    ## @brief Identificador de compatibilidad bitacora-fsrs-5-v1 que acompaña a los logs históricos.
    version = "bitacora-fsrs-5-v1"

    ## @brief Carga una tabla de coeficientes sin recurrir a paquetes externos de FSRS.
    # @details Conserva la secuencia weights en self.w y exige sus 19 posiciones, que gobiernan estabilidad,
    # dificultad y memoria de corto plazo.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param weights Tupla de 19 coeficientes; por defecto usa DEFAULT_WEIGHTS caracterizados en el
    # repositorio.
    # @return None; inicializa el evaluador.
    # @exception ValueError si no se reciben exactamente 19 pesos.
    def __init__(self, weights: tuple[float, ...] = DEFAULT_WEIGHTS):
        # self.w conserva los 19 coeficientes para que todas las transiciones y la caracterización usen la misma tabla.
        if len(weights) != 19:
            raise ValueError("FSRS-5 requiere 19 pesos")
        ## @brief Tabla de 19 coeficientes aplicada por todas las fórmulas del evaluador; no se recalcula por
        # respuesta.
        self.w = weights

    ## @brief Calcula la recuperabilidad con la curva de olvido propia.
    # @details Evalúa (1 + FACTOR * elapsed_days / stability) elevado a DECAY. Estabilidad no positiva
    # devuelve cero; los consumidores calculan los días transcurridos no negativos.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param stability Estabilidad previa en días.
    # @param elapsed_days Días fraccionarios desde la respuesta anterior.
    # @return Estimación R del recuerdo antes de responder.
    def retrievability(self, stability: float, elapsed_days: float) -> float:
        # La curva estima probabilidad de recuerdo a partir de días transcurridos; estabilidad nula representa R=0.
        if stability <= 0:
            return 0.0
        return (1 + FACTOR * elapsed_days / stability) ** DECAY

    ## @brief Invierte la curva de olvido para alcanzar la retención objetivo.
    # @details Utiliza DESIRED_RETENTION, FACTOR y DECAY del mismo evaluador. El redondeo y el mínimo de días
    # se aplican después en schedule.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param stability Estabilidad ya actualizada tras la respuesta que se programa.
    # @return Intervalo teórico en días como float.
    def interval_days(self, stability: float) -> float:
        # Invierte la misma curva para hallar el intervalo que alcanza DESIRED_RETENTION, sin crear otro planificador.
        return (stability / FACTOR) * (DESIRED_RETENTION ** (1 / DECAY) - 1)

    ## @brief Deriva la dificultad inicial de una pregunta según su primera respuesta.
    # @details Combina w4/w5 con el rating y limita el resultado a 1–10 mediante clamp.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @return Dificultad inicial válida para el estado de memoria.
    def _initial_difficulty(self, rating: int) -> float:
        return clamp(self.w[4] - math.exp(self.w[5] * (rating - 1)) + 1, 1, 10)

    ## @brief Actualiza la dificultad con ajuste por respuesta y retorno hacia una referencia.
    # @details d parte de la dificultad previa, aplica w6 según rating y mezcla w7 con la dificultad inicial
    # de easy antes de acotarla.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param difficulty Dificultad del estado inmediatamente anterior.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @return Nueva dificultad en [1, 10].
    def _next_difficulty(self, difficulty: float, rating: int) -> float:
        # d ajusta la dificultad por respuesta y aplica retorno hacia la inicial de easy, acotando el resultado a 1–10.
        d = difficulty - self.w[6] * (rating - 3)
        d = self.w[7] * self._initial_difficulty(4) + (1 - self.w[7]) * d
        return clamp(d, 1, 10)

    ## @brief Calcula el crecimiento de estabilidad tras recordar una pregunta en repaso.
    # @details Combina dificultad, estabilidad previa y recuperabilidad con w8–w10; hard_penalty y easy_bonus
    # aplican los coeficientes específicos de esos ratings.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param d Dificultad previa, usada para modular el crecimiento de memoria.
    # @param s Estabilidad previa en días.
    # @param r Recuperabilidad previa a responder, calculada por la misma curva.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @return Estabilidad calculada en días.
    def _stability_recall(self, d: float, s: float, r: float, rating: int) -> float:
        # d es dificultad, s estabilidad en días y r recuperabilidad previa; hard/easy modulan el crecimiento por acierto.
        hard_penalty = self.w[15] if rating == 2 else 1.0
        easy_bonus = self.w[16] if rating == 4 else 1.0
        return s * (
            1
            + math.exp(self.w[8])
            * (11 - d)
            * s ** (-self.w[9])
            * (math.exp(self.w[10] * (1 - r)) - 1)
            * hard_penalty
            * easy_bonus
        )

    ## @brief Estima la estabilidad después de olvidar una pregunta en repaso.
    # @details Aplica w11–w14 sobre dificultad, estabilidad y recuperabilidad previas; schedule limita
    # posteriormente el resultado para no superar la estabilidad anterior.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param d Dificultad antes del fallo.
    # @param s Estabilidad antes del fallo, en días.
    # @param r Recuperabilidad estimada antes de responder.
    # @return Estabilidad candidata después del fallo, en días.
    def _stability_forget(self, d: float, s: float, r: float) -> float:
        # Tras olvidar se estima una estabilidad nueva con la dificultad y memoria previas; schedule limita su aumento.
        return (
            self.w[11]
            * d ** (-self.w[12])
            * ((s + 1) ** self.w[13] - 1)
            * math.exp(self.w[14] * (1 - r))
        )

    ## @brief Actualiza la memoria de las fases learning y relearning.
    # @details La fórmula exponencial con w17/w18 modela el repaso intradía y se aplica antes de decidir el
    # siguiente vencimiento.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param s Estabilidad de memoria previa al repaso corto.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @return Nueva estabilidad de corto plazo, en días.
    def _stability_short_term(self, s: float, rating: int) -> float:
        # w17/w18 ajustan la memoria de learning/relearning sin aplicar la fórmula de acierto de largo plazo.
        return s * math.exp(self.w[17] * (rating - 3 + self.w[18]))

    ## @brief Aplica una respuesta sin modificar el CardState recibido.
    # @details Copia state; inicializa una pregunta new o calcula elapsed/R y las transiciones de memoria.
    # Suma reps/lapses y fija last_review. Again programa diez minutos; un acierto programa días redondeados
    # con mínimo de uno.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param state Estado FSRS o snapshot que se valida o usa como punto de partida del cálculo.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @param now Instante de referencia para el cálculo; None usa la hora actual cuando la función lo admite.
    # @return CardState nuevo con métricas, fase y próximo due.
    # @exception ValueError si rating no pertenece a 1, 2, 3 o 4.
    def schedule(self, state: CardState, rating: int, now: datetime) -> CardState:
        # Se copia state para no mutar el argumento; now y el rating persistido hacen reproducible cada transición.
        if rating not in (1, 2, 3, 4):
            raise ValueError(f"rating inválido: {rating}")
        new = CardState(**vars(state))

        if state.state == "new":
            new.stability = self.w[rating - 1]
            new.difficulty = self._initial_difficulty(rating)
        else:
            elapsed = max(
                # elapsed usa días fraccionarios y nunca negativos; r evalúa el olvido antes de actualizar estabilidad.
                (now - (state.last_review or now)).total_seconds() / 86400, 0.0
            )
            r = self.retrievability(state.stability, elapsed)
            new.difficulty = self._next_difficulty(state.difficulty, rating)
            if state.state in ("learning", "relearning"):
                new.stability = self._stability_short_term(state.stability, rating)
            elif rating == 1:
                new.stability = min(
                    self._stability_forget(state.difficulty, state.stability, r),
                    state.stability,
                )
            else:
                new.stability = self._stability_recall(
                    state.difficulty, state.stability, r, rating
                )

        new.reps = state.reps + 1
        # Cada log suma una repetición; los fallos suman lapses, conservando last_review en el instante de respuesta.
        new.lapses = state.lapses + (1 if rating == 1 else 0)
        new.last_review = now

        if rating == 1:
            new.state = "learning" if state.state == "new" else "relearning"
            new.due = now + AGAIN_DELAY
        else:
            interval = max(
                # El intervalo se redondea a días enteros para persistir un due estable y respetar el mínimo diario.
                MIN_INTERVAL_DAYS, round(self.interval_days(new.stability))
            )
            new.state = "review"
            new.due = now + timedelta(days=interval)
        return new
