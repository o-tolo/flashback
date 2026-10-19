"""Interfaz Scheduler (decisión 24): dado estado + valoración + instante → nuevo estado.

El algoritmo es intercambiable; `review_logs` conserva el historial crudo para
recalcular todos los estados con cualquier algoritmo futuro.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass
class CardState:
    stability: float = 0.0
    difficulty: float = 0.0
    due: datetime | None = None
    state: str = "new"  # new | learning | review | relearning
    reps: int = 0
    lapses: int = 0
    last_review: datetime | None = None


class Scheduler(Protocol):
    version: str

    def retrievability(self, stability: float, elapsed_days: float) -> float:
        """Estimación de recuerdo con las mismas reglas que schedule."""
        ...

    def schedule(self, state: CardState, rating: int, now: datetime) -> CardState:
        """rating: 1=Again, 2=Hard, 3=Good, 4=Easy."""
        ...
