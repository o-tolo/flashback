"""FSRS-5 implementado en el repositorio (decisión 24). Sin paquetes de caja negra.

Fórmulas públicas (fsrs4anki / open-spaced-repetition). Pesos por defecto FSRS-5
(19 parámetros); tunables al instanciar. w17/w18 gobiernan el repaso intradía
(estados learning/relearning).
"""

import math
from datetime import datetime, timedelta

from .base import CardState

DECAY = -0.5
FACTOR = 0.9 ** (1 / DECAY) - 1  # 19/81
DESIRED_RETENTION = 0.9

DEFAULT_WEIGHTS = (
    0.2121, 1.2931, 2.3065, 8.2956,  # w0-w3: estabilidad inicial por rating
    6.4133, 0.8334,                  # w4, w5: dificultad inicial
    3.0194, 0.001,                   # w6, w7: transición de dificultad
    1.8722, 0.1666, 0.796,           # w8-w10: estabilidad tras acierto
    1.4835, 0.0614, 0.2629, 1.6483,  # w11-w14: estabilidad tras fallo
    0.6014, 1.8729,                  # w15 (Hard), w16 (Easy)
    0.5425, 0.0912,                  # w17, w18: repaso intradía
)

MIN_INTERVAL_DAYS = 1
AGAIN_DELAY = timedelta(minutes=10)


def clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


class FSRSScheduler:
    version = "bitacora-fsrs-5-v1"

    def __init__(self, weights: tuple[float, ...] = DEFAULT_WEIGHTS):
        if len(weights) != 19:
            raise ValueError("FSRS-5 requiere 19 pesos")
        self.w = weights

    def retrievability(self, stability: float, elapsed_days: float) -> float:
        if stability <= 0:
            return 0.0
        return (1 + FACTOR * elapsed_days / stability) ** DECAY

    def interval_days(self, stability: float) -> float:
        return (stability / FACTOR) * (DESIRED_RETENTION ** (1 / DECAY) - 1)

    def _initial_difficulty(self, rating: int) -> float:
        return clamp(self.w[4] - math.exp(self.w[5] * (rating - 1)) + 1, 1, 10)

    def _next_difficulty(self, difficulty: float, rating: int) -> float:
        d = difficulty - self.w[6] * (rating - 3)
        d = self.w[7] * self._initial_difficulty(4) + (1 - self.w[7]) * d
        return clamp(d, 1, 10)

    def _stability_recall(self, d: float, s: float, r: float, rating: int) -> float:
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

    def _stability_forget(self, d: float, s: float, r: float) -> float:
        return (
            self.w[11]
            * d ** (-self.w[12])
            * ((s + 1) ** self.w[13] - 1)
            * math.exp(self.w[14] * (1 - r))
        )

    def _stability_short_term(self, s: float, rating: int) -> float:
        return s * math.exp(self.w[17] * (rating - 3 + self.w[18]))

    def schedule(self, state: CardState, rating: int, now: datetime) -> CardState:
        if rating not in (1, 2, 3, 4):
            raise ValueError(f"rating inválido: {rating}")
        new = CardState(**vars(state))

        if state.state == "new":
            new.stability = self.w[rating - 1]
            new.difficulty = self._initial_difficulty(rating)
        else:
            elapsed = max(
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
        new.lapses = state.lapses + (1 if rating == 1 else 0)
        new.last_review = now

        if rating == 1:
            new.state = "learning" if state.state == "new" else "relearning"
            new.due = now + AGAIN_DELAY
        else:
            interval = max(
                MIN_INTERVAL_DAYS, round(self.interval_days(new.stability))
            )
            new.state = "review"
            new.due = now + timedelta(days=interval)
        return new
