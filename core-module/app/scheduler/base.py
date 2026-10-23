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
# @details Agrupa métricas, fechas y contadores que schedule transforma y el replay puede reconstruir desde un
# estado inicial o un checkpoint.
@dataclass
class CardState:
    # stability expresa memoria en días, difficulty dificultad y due la próxima fecha de repaso calculada.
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
    # reps cuenta respuestas aplicadas; lapses cuenta fallos y last_review fija el origen de la curva de olvido.
    ## @brief Número acumulado de ratings again, también durante aprendizaje; no puede superar reps en estados
    # válidos.
    lapses: int = 0
    ## @brief Instante de la última respuesta reproducida, usado para medir el olvido antes de la siguiente.
    last_review: datetime | None = None


## @brief Define las operaciones que comparten reseñas, replay y selección diaria.
# @details version identifica las reglas históricas compatibles; una versión nueva debe mantener un evaluador
# de los logs anteriores para permitir su reconstrucción segura.
class Scheduler(Protocol):
    # version identifica reglas/pesos compatibles con cada log; cambiar algoritmo exige conservar su evaluador histórico.
    ## @brief Identificador interno persistido con cada log para comprobar compatibilidad del evaluador
    # histórico.
    version: str

    ## @brief Estima el recuerdo con la curva del mismo planificador que actualiza estados.
    # @details Permite ordenar urgencia en el plan diario sin introducir un segundo algoritmo ni modificar la
    # memoria persistida.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param stability Estabilidad de memoria en días; cero representa memoria no inicializada.
    # @param elapsed_days Días fraccionarios transcurridos desde el último repaso.
    # @return Recuperabilidad estimada como valor numérico.
    def retrievability(self, stability: float, elapsed_days: float) -> float:
        """Estimación de recuerdo con las mismas reglas que schedule."""
        ...

    ## @brief Calcula el siguiente estado a partir de una respuesta histórica.
    # @details La implementación debe consumir el rating ya persistido y mantener determinismo para reproducir
    # logs ordenados; la persistencia del resultado pertenece al servicio llamador.
    # @param self Instancia cuyos servicios o atributos se consultan en esta operación.
    # @param state Estado FSRS o snapshot que se valida o usa como punto de partida del cálculo.
    # @param rating Valoración FSRS: 1=again, 2=hard, 3=good y 4=easy.
    # @param now Instante de referencia para el cálculo; None usa la hora actual cuando la función lo admite.
    # @return Nuevo CardState después de aplicar una respuesta.
    def schedule(self, state: CardState, rating: int, now: datetime) -> CardState:
        """rating: 1=Again, 2=Hard, 3=Good, 4=Easy."""
        ...
