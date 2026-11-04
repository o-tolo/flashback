## @file base.py
# @brief Contrato del planificador y estado de memoria independiente del ORM.

"""Interfaz Scheduler (decisión 24): dado estado + valoración + instante → nuevo estado.

El algoritmo es intercambiable; `review_logs` conserva el historial crudo para
recalcular todos los estados con cualquier algoritmo futuro.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


## @brief Representa el estado de memoria como un valor desacoplado de SQLite.
# @details Reúne métricas, fechas y contadores para calcular o reconstruir el progreso de una pregunta.
@dataclass
class CardState:
    ## @brief Estabilidad de memoria en días; cero en una pregunta nueva, antes de aplicar su primer rating.
    stability: float = 0.0
    ## @brief Dificultad sin unidades; cero al crear el estado y 1–10 en las transiciones del FSRS actual.
    difficulty: float = 0.0
    ## @brief Próximo instante de repaso; None hasta programar una respuesta inicial.
    due: datetime | None = None
    ## @brief Fase de memoria: new, learning, review o relearning; independiente del status editorial.
    state: str = "new"  # new | learning | review | relearning
    ## @brief Número acumulado de reseñas aplicadas, incluidos aciertos y fallos.
    reps: int = 0
    ## @brief Número acumulado de ratings again, también durante aprendizaje; no puede superar reps en estados
    # válidos.
    lapses: int = 0
    ## @brief Instante de la última respuesta reproducida, usado para medir el olvido antes de la siguiente.
    last_review: datetime | None = None


## @brief Define las operaciones que comparten reseñas, replay y selección diaria.
# @details Comparte la actualización de memoria y la estimación de recuerdo entre reseñas, replay y selección
# diaria.
class Scheduler(Protocol):
    ## @brief Identificador interno persistido con cada log para comprobar compatibilidad del evaluador
    # histórico.
    version: str

    ## @brief Estima el recuerdo con la curva del mismo planificador que actualiza estados.
    # @details Calcula el recuerdo con las mismas reglas usadas al actualizar la memoria.
    # @param self Instancia de Scheduler.
    # @param stability Estabilidad de memoria en días; cero representa memoria no inicializada.
    # @param elapsed_days Días fraccionarios transcurridos desde el último repaso.
    # @return Recuperabilidad estimada como valor numérico.
    def retrievability(self, stability: float, elapsed_days: float) -> float:
        """Estimación de recuerdo con las mismas reglas que schedule."""
        ...

    ## @brief Calcula el siguiente estado a partir de una respuesta histórica.
    # @details Aplica el rating histórico al estado recibido; el servicio llamador guarda el resultado.
    # @param self Instancia de Scheduler.
    # @param state Estado FSRS o snapshot que se valida o usa como punto de partida del cálculo.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @param now Instante de la respuesta, compatible con las fechas del estado.
    # @return Nuevo CardState después de aplicar una respuesta.
    def schedule(self, state: CardState, rating: int, now: datetime) -> CardState:
        """rating: 1=Again, 2=Hard, 3=Good, 4=Easy."""
        ...
