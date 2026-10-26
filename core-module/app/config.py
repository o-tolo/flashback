## @file config.py
# @brief Configura la ingesta, la generación, la cola y el estudio del núcleo.
# @details Settings lee el entorno; get_settings comparte una instancia por proceso.
# Las propiedades de rutas comprueban sus destinos al consultarlas.

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


## @brief Reúne las opciones del núcleo y valida sus valores.
# @details Pydantic convierte el entorno a los tipos declarados y aplica los límites de Field.
# El validador posterior comprueba distractores, zona horaria y umbrales FSRS.
class Settings(BaseSettings):
    """Toda clave tunable vive aquí (tabla 1.7 de la spec). Nada literal en código."""

    ## @brief Lee las variables de entorno sin prefijo ni distinción de mayúsculas.
    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)

    ## @brief Fija la raíz del almacenamiento persistente.
    # @details ./data es relativo al directorio de ejecución; data_path resuelve y comprueba las
    # rutas derivadas.
    data_dir: Path = Path("./data")

    ## @brief Fija el mínimo orientativo para fusionar secciones compatibles.
    # @details Usa tokens estimados a razón de unos cuatro caracteres por token; no impone un mínimo
    # a cada fragmento.
    chunk_min_tokens: int = 150
    ## @brief Fija el objetivo máximo al dividir secciones Markdown.
    # @details Usa la misma estimación que chunk_min_tokens; un bloque indivisible puede superar el
    # objetivo.
    # @note Settings no comprueba límites ni el orden relativo de ambos tamaños.
    chunk_max_tokens: int = 700

    ## @brief Fija la similitud coseno que debe superarse para descartar un duplicado.
    # @details La comparación es estricta; las similitudes restantes pueden pasar al juez según
    # dedup_judge_threshold.
    dedup_drop_threshold: float = 0.88
    ## @brief Fija la similitud coseno mínima inclusiva para solicitar un juicio de duplicidad.
    # @note Settings no acota los umbrales de similitud ni comprueba su orden relativo.
    dedup_judge_threshold: float = 0.78
    ## @brief Fija la probabilidad de auditar la calidad de una pregunta generada.
    # @details Se audita si random.random() es menor que este valor; 0.25 equivale a un 25 %
    # esperado.
    # @note Settings no valida el intervalo de probabilidad.
    judge_qa_sampling: float = 0.25

    ## @brief Fija los minutos de reserva añadidos a la hora UTC por claim y heartbeat.
    # @details La caducidad permite recuperar el trabajo; no basta por sí sola para rechazar un
    # resultado válido.
    lease_minutes: int = 5
    ## @brief Limita las reclamaciones consumidas antes de fallar una reserva caducada.
    # @details Se compara con Job.attempts; claim suma un intento y release lo devuelve.
    job_max_attempts: int = 3

    ## @brief Limita las preguntas estrenadas por día local.
    # @details Admite de 0 a 10000; cuenta la primera respuesta histórica de cada pregunta.
    # Descuenta el uso global, incluso al filtrar por cursos o grupos.
    # Cero permite planificar solo repasos de preguntas ya estrenadas.
    new_questions_per_day: int = Field(default=20, ge=0, le=10000)
    ## @brief Limita los repasos planificables por día local.
    # @details Admite de 1 a 10000; descuenta los eventos ReviewLog del día, incluidos estrenos y
    # repeticiones.
    # La cuota de preguntas nuevas se aplica además de este presupuesto.
    daily_question_budget: int = Field(default=50, ge=1, le=10000)
    ## @brief Fija el número diario de respuestas para medir progreso y racha.
    # @details Admite de 1 a 10000, con independencia del máximo daily_question_budget usado al
    # planificar.
    daily_review_goal: int = Field(default=20, ge=1, le=10000)
    ## @brief Conserva por compatibilidad la antigua meta de sesión en minutos.
    # @note No interviene en la planificación, la meta por repasos ni la racha actuales.
    session_goal_minutes: int = 20
    ## @brief Selecciona la zona IANA que delimita los días de estudio.
    # @details ZoneInfo valida el nombre; cuotas y rachas siguen sus cambios de offset, con
    # instantes persistidos en UTC.
    user_timezone: str = "Europe/Madrid"

    ## @brief Fija el umbral en milisegundos por debajo del cual un acierto recibe easy.
    # @details Exige 0 <= fsrs_fast_ms <= fsrs_slow_ms; un fallo recibe again con independencia del
    # tiempo.
    fsrs_fast_ms: int = 4000
    ## @brief Fija el umbral en milisegundos por encima del cual un acierto recibe hard.
    # @details Los aciertos entre ambos umbrales, incluidos sus extremos, reciben good.
    fsrs_slow_ms: int = 12000

    ## @brief Fija el máximo de respuestas incorrectas almacenadas por pregunta.
    # @details Exige al menos una y una reserva mayor o igual que distractors_shown; la respuesta
    # correcta queda aparte.
    distractors_stored: int = Field(default=5, ge=1)
    ## @brief Fija cuántos distractores acompañan a la respuesta correcta en un repaso.
    # @details Exige al menos uno y no puede superar distractors_stored; los servicios comprueban
    # que el MCQ tenga suficientes.
    distractors_shown: int = Field(default=3, ge=1)

    ## @brief Comprueba la reserva de distractores, la zona horaria y los umbrales FSRS.
    # @details Se ejecuta tras convertir y validar los campos con Pydantic.
    # @param self Configuración cuyos campos relacionados comprobamos.
    # @return La misma instancia Settings, sin modificar sus campos.
    # @exception ValueError Si distractors_stored < distractors_shown, ZoneInfo rechaza la zona
    # o no se cumple 0 <= fsrs_fast_ms <= fsrs_slow_ms.
    # @note Pydantic incorpora estos fallos a ValidationError al construir Settings.
    @model_validator(mode="after")
    def validate_distractor_limits(self):
        if self.distractors_stored < self.distractors_shown:
            raise ValueError("DISTRACTORS_STORED debe ser >= DISTRACTORS_SHOWN")
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(self.user_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("USER_TIMEZONE desconocida") from exc
        if not 0 <= self.fsrs_fast_ms <= self.fsrs_slow_ms:
            raise ValueError("se requiere 0 <= FSRS_FAST_MS <= FSRS_SLOW_MS")
        return self

    ## @brief Activa la normalización del texto al calcular hashes de fragmentos.
    # @details Usa normalize_text para reconocer contenido equivalente al reingerir.
    # El hash de Document sigue usando el Markdown íntegro en UTF-8.
    hash_normalized: bool = False

    ## @brief Asigna la prioridad de cola a las solicitudes manuales.
    # @details La cola atiende primero el número mayor; por defecto, las manuales preceden a jueces
    # y generación masiva.
    priority_manual: int = 10
    ## @brief Asigna la prioridad de cola a los juicios de calidad y duplicidad.
    # @details La cola desempata prioridades iguales por antigüedad del trabajo.
    priority_judge: int = 5
    ## @brief Asigna la prioridad de cola a la generación masiva.
    # @note Settings no exige mantener el orden relativo de las tres prioridades.
    priority_bulk: int = 0

    ## @brief Fija la URL del servicio de embeddings.
    # @details EmbeddingClient retira las barras finales y añade /api/embed.
    embedding_base_url: str = "http://gpu-pc:11434"
    ## @brief Selecciona el modelo remoto de embeddings.
    # @details Sus vectores deben ser compatibles con embedding_dim y los índices del almacén.
    embedding_model: str = "jina-embeddings-v5-text-small"
    ## @brief Fija el número de componentes de los vectores y del esquema vectorial.
    # @details Las respuestas remotas con otra longitud se rechazan y dejan contenido pendiente de
    # vectorización.
    # @note Cambiarlo no convierte los vectores ni las tablas existentes.
    embedding_dim: int = 1024
    ## @brief Fija el tiempo de espera de httpx para vectorizar, en segundos.
    # @details Los fallos HTTP dejan contenido pendiente para reintentar después.
    embedding_timeout_s: float = 30.0
    ## @brief Limita la carga de materiales subidos, en bytes.
    # @details Exige al menos un byte; 10000000 bytes equivalen a 10 MB decimales.
    max_upload_bytes: int = Field(default=10_000_000, ge=1)
    ## @brief Limita los artefactos Markdown generados, en bytes UTF-8.
    # @details Exige al menos un byte y se aplica a resúmenes documentales y al cuaderno del curso.
    max_artifact_bytes: int = Field(default=1_000_000, ge=1)
    ## @brief Limita los enunciados recientes del documento enviados como ejemplos que evitar.
    # @details Admite de 0 a 1000; cero omite esta selección del contexto de generación.
    generation_avoid_recent: int = Field(default=20, ge=0, le=1000)
    ## @brief Limita las preguntas similares del curso buscadas para evitar repeticiones.
    # @details Admite de 0 a 100; solo se buscan si existe un vector de origen y el límite es
    # distinto de cero.
    generation_avoid_similar: int = Field(default=10, ge=0, le=100)
    ## @brief Limita los caracteres de contexto de cada fragmento vecino.
    # @details Admite de 0 a 10000 por vecino anterior o posterior; cero omite ambos contextos.
    generation_background_chars: int = Field(default=1200, ge=0, le=10000)
    ## @brief Limita las preguntas pendientes por tanda de reintentos de vectorización.
    # @details Admite de 1 a 500 preguntas por lote, sin fijar un intervalo temporal.
    embedding_retry_batch: int = Field(default=100, ge=1, le=500)

    ## @brief Recupera la ruta validada de la base SQLite bajo data_dir.
    # @param self Configuración que aporta la raíz del almacén a data_path.
    # @return Path absoluto de bitacora.db, aunque el archivo no exista.
    # @exception UnsafePathError Si el destino escapa de la raíz o hay enlaces simbólicos bajo ella.
    @property
    def db_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "bitacora.db")

    ## @brief Recupera la ruta validada de la configuración de dispositivos bajo data_dir.
    # @param self Configuración que aporta la raíz del almacén a data_path.
    # @return Path absoluto de devices.conf, aunque el archivo no exista.
    # @exception UnsafePathError Si el destino escapa de la raíz o hay enlaces simbólicos bajo ella.
    @property
    def devices_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "devices.conf")

    ## @brief Recupera la raíz validada de los directorios de cursos bajo data_dir.
    # @param self Configuración que aporta la raíz del almacén a data_path.
    # @return Path absoluto de courses, aunque el directorio no exista.
    # @exception UnsafePathError Si el destino escapa de la raíz o hay enlaces simbólicos bajo ella.
    @property
    def courses_dir(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "courses")


## @brief Recupera la configuración compartida del proceso.
# @details La primera llamada construye Settings; lru_cache reutiliza la instancia en las
# siguientes.
# @return Instancia Settings validada y guardada en caché.
# @exception ValidationError Si falla la conversión de tipos o la validación de Settings.
# @note El objeto es mutable y compartido. Para releer el entorno, usa get_settings.cache_clear()
# o reinicia el proceso.
@lru_cache
def get_settings() -> Settings:
    return Settings()
