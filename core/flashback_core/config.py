## @file config.py
# @brief Configura la ingesta, la generación, la cola y el estudio del núcleo.
# @details Settings lee el entorno; get_settings comparte una instancia por proceso.
# Las propiedades de rutas comprueban sus destinos al consultarlas.

from functools import lru_cache
from typing import Literal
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
    backup_db_interval_h: int = Field(default=72, ge=1)
    backup_db_keep: int = Field(default=5, ge=1)
    backup_questions_keep: int = Field(default=30, ge=1)
    backup_stale_warn_h: int = Field(default=96, ge=1)
    backup_questions_min_interval_s: int = Field(default=60, ge=0)

    ## @brief Fija el mínimo orientativo para fusionar secciones compatibles.
    # @details Usa tokens estimados a razón de unos cuatro caracteres por token; no impone un mínimo
    # a cada fragmento.
    source_max_bytes: int = Field(default=50_000_000, ge=1)
    pdf_min_text_chars_per_page: int = Field(default=100, ge=1)
    source_unit_max_tokens: int = Field(default=1500, ge=1)
    source_unit_min_tokens: int = Field(default=150, ge=0)

    build_window_tokens: int = Field(default=6000, ge=1)
    build_outline_max_tokens: int = Field(default=60000, ge=1)
    build_topic_max_input_tokens: int = Field(default=40000, ge=1)
    build_ref_candidates: int = Field(default=15, ge=1)
    build_ref_max_tokens: int = Field(default=15000, ge=1)
    build_plan_rounds: int = Field(default=2, ge=0)
    build_fix_rounds: int = Field(default=2, ge=0)
    build_require_outline_approval: bool = False
    generation_require_confirmation: bool = False

    chunk_min_tokens: int = 150
    ## @brief Fija el objetivo máximo al dividir secciones Markdown.
    # @details Usa la misma estimación que chunk_min_tokens; un bloque indivisible puede superar el
    # objetivo.
    # @note Settings no comprueba límites ni el orden relativo de ambos tamaños.
    chunk_max_tokens: int = 700

    ## @brief Fija la similitud coseno mínima inclusiva para solicitar un juicio de duplicidad.
    # @note Settings no acota los umbrales de similitud ni comprueba su orden relativo.
    dedup_judge_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    ## @brief Similitud coseno mínima entre claims de nodos para que decida el juez de duplicados (T, grafo).
    # @note Con embeddinggemma-2 y el prefijo de similitud los textos sin relación ya puntúan ~0,75. Calibrado sobre 473 pares
    # juzgados de `ia` (el 83 % salió `distinct`): con 0,88 el juez recibe el 36 % de los pares y conserva el 85 % de los
    # `same` (los que se pierden son paráfrasis entre gallego y castellano); con 0,90 se pierde el 30 %.
    node_judge_threshold: float = Field(default=0.88, ge=0.0, le=1.0)
    ## @brief Vecinos máximos que se entregan al juez por cada nodo candidato.
    node_judge_max_candidates: int = Field(default=6, ge=1, le=10)
    ## @brief Nodos máximos que se agrupan en un trabajo node_question (un trabajo por fragmento y lote).
    node_question_batch: int = Field(default=6, ge=1, le=20)
    ## @brief Nodos máximos que puede devolver la extracción de un fragmento.
    node_max_per_chunk: int = Field(default=8, ge=1, le=30)
    ## @brief Activa la consolidación de padres (`link_parents`): decide de qué depende cada nodo que quedó sin padre.
    graph_link_parents: bool = True
    ## @brief Nodos máximos por trabajo link_parents (un trabajo por sección y lote).
    link_parents_batch: int = Field(default=6, ge=1, le=20)
    ## @brief Nodos y chunks candidatos que la recuperación híbrida entrega a link_parents por cada nodo.
    # @note En `ia` el padre real estaba entre los 5 primeros nodos el 82 % de las veces y su chunk entre los 5 primeros el 69 %.
    link_candidates_nodes: int = Field(default=5, ge=1, le=15)
    link_candidates_chunks: int = Field(default=5, ge=1, le=15)
    ## @brief Caracteres de claim o de extracto de chunk que se muestran de cada candidato.
    link_excerpt_chars: int = Field(default=400, ge=100, le=2000)
    ## @brief Permite que la adopción de stubs use conocimiento general del LLM como último recurso.
    graph_external_parents: bool = True
    ## @brief Stubs máximos por trabajo adopt_stub (un trabajo por documento y lote); su verificación va agrupada igual.
    # @note Cada llamada al backend gasta ~12,7k tokens de entrada aunque el payload sea pequeño: agrupar es lo que más ahorra.
    graph_adopt_batch: int = Field(default=6, ge=1, le=20)
    ## @brief Fija los minutos de reserva añadidos a la hora UTC por claim y heartbeat.
    # @details La caducidad permite recuperar el trabajo; no basta por sí sola para rechazar un
    # resultado válido.
    lease_minutes: int = 5
    ## @brief Limita las reclamaciones consumidas antes de fallar una reserva caducada.
    # @details Se compara con Job.attempts; claim suma un intento y release lo devuelve.
    job_max_attempts: int = 3

    ## @brief Límite opcional de preguntas estrenadas por día local.
    # @details Por defecto 10000 (el máximo admitido), es decir, sin límite: el único tope de una sesión es el
    # tamaño que elige el usuario. Bajar este valor y daily_question_budget reproduce los cupos diarios de Anki.
    # Admite de 0 a 10000; cuenta la primera respuesta histórica de cada pregunta.
    # Descuenta el uso global, incluso al filtrar por cursos o grupos.
    # Cero permite planificar solo repasos de preguntas ya estrenadas.
    new_questions_per_day: int = Field(default=10000, ge=0, le=10000)
    ## @brief Límite opcional de repasos planificables por día local (10000 = sin límite).
    # @details Admite de 1 a 10000; descuenta los eventos ReviewLog del día, incluidos estrenos y
    # repeticiones.
    # La cuota de preguntas nuevas se aplica además de este presupuesto.
    daily_question_budget: int = Field(default=10000, ge=1, le=10000)
    ## @brief Fija el número diario de respuestas para medir progreso y racha.
    # @details Admite de 1 a 10000, con independencia del máximo daily_question_budget usado al
    # planificar.
    daily_review_goal: int = Field(default=20, ge=1, le=10000)
    ## @brief Elige la versión del algoritmo de selección diaria que publica el Core.
    # @details weighted-finish-v4 es v3 más el enfriamiento: una pregunta repasada hace menos de 24 h (en la práctica, un
    # fallo, que FSRS vuelve a vencer a los 10 minutos) deja de competir con los repasos y las nuevas y solo rellena al final
    # de la cola, de la más antigua a la más reciente (services/planning.py COOLDOWN). weighted-finish-v3 es v2 más el
    # bloqueo por prerrequisitos del grafo y la propagación del fallo al padre inmediato (GRAFO.md §8). weighted-finish-v2 desempata por el hash SHA-256 del UUID de la pregunta, de modo que
    # las nuevas se mezclan entre asignaturas. weighted-finish-v1 desempata por course_id (las
    # nuevas salen asignatura a asignatura). Cambiarla cambia la huella de parámetros: los móviles
    # hacen un bootstrap nuevo, sin reinstalar la app. Un APK anterior rechaza v4: instala primero la app.
    selection_version: Literal["weighted-finish-v1", "weighted-finish-v2", "weighted-finish-v3", "weighted-finish-v4"] = "weighted-finish-v4"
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
        if self.backup_stale_warn_h <= self.backup_db_interval_h:
            raise ValueError("BACKUP_STALE_WARN_H debe ser mayor que BACKUP_DB_INTERVAL_H")
        if self.source_unit_min_tokens >= self.source_unit_max_tokens:
            raise ValueError("se requiere SOURCE_UNIT_MIN_TOKENS < SOURCE_UNIT_MAX_TOKENS")
        if self.distractors_stored < self.distractors_shown:
            raise ValueError("DISTRACTORS_STORED debe ser >= DISTRACTORS_SHOWN")
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(self.user_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("USER_TIMEZONE desconocida") from exc
        if not 0 <= self.fsrs_fast_ms <= self.fsrs_slow_ms:
            raise ValueError("se requiere 0 <= FSRS_FAST_MS <= FSRS_SLOW_MS")
        if self.chunk_min_tokens >= self.chunk_max_tokens and self.chunk_min_tokens != 0:
            raise ValueError("se requiere CHUNK_MIN_TOKENS < CHUNK_MAX_TOKENS")
        if self.lease_minutes * 60 < 4 * self.queue_heartbeat_interval_s:
            raise ValueError("LEASE_MINUTES debe ser mucho mayor que QUEUE_HEARTBEAT_INTERVAL_S")
        if self.queue_default_mode not in ("paused", "run_n", "drain", "window"):
            raise ValueError("QUEUE_DEFAULT_MODE desconocido")
        if self.embedding_api not in ("ollama", "openai"):
            raise ValueError("EMBEDDING_API debe ser ollama u openai")
        return self

    ## @brief Modo inicial de la compuerta de la cola en una instalación nueva (N7).
    queue_default_mode: str = "paused"
    ## @brief Intervalo de heartbeat indicado al Worker; define la latencia máxima de una parada.
    queue_heartbeat_interval_s: int = Field(default=15, ge=1, le=300)
    ## @brief retry_after_s por defecto cuando claim no entrega trabajo.
    queue_claim_retry_s: int = Field(default=20, ge=5, le=60)
    ## @brief Guarda el texto completo del prompt en generation_runs cuando el Worker lo envía.
    persist_prompt_text: bool = False
    ## @brief Tamaño máximo (tokens estimados) del diario de asignatura ya compactado (D19); se pasa al Worker.
    journal_max_tokens: int = Field(default=2000, ge=100)
    ## @brief journal_compact se lanza al terminar la actividad de la asignatura. Si las entradas sin compactar
    # superan estos tokens estimados se compacta antes, aunque siga habiendo trabajo (limita el tamaño del trabajo).
    journal_force_tokens: int = Field(default=12000, ge=100)
    ## @brief Reintentos locales del Worker tras un fallo de esquema (documentado aquí; lo aplica el Worker).
    worker_validation_retries: int = Field(default=1, ge=0, le=5)

    ## @brief Marca `Secure` en la cookie de la UI (sin HTTPS obligatorio, decisión del usuario).
    ui_cookie_secure: bool = False
    ## @brief Duración de la sesión de la UI web, en horas.
    ui_session_hours: int = Field(default=168, ge=1, le=24 * 365)

    ## @brief Ejecuta el lint al ingerir y guarda el informe en el documento.
    lint_enabled: bool = True
    ## @brief Si es verdadero, un Apunte con lint_status=error no genera preguntas.
    lint_errors_block_generation: bool = False
    ## @brief Profundidad máxima de encabezados que el lint considera correcta.
    lint_max_heading_depth: int = Field(default=4, ge=1, le=6)
    ## @brief Tokens por debajo de los cuales una sección se considera casi vacía.
    lint_min_section_tokens: int = Field(default=40, ge=0)
    ## @brief Palabras mínimas de una sección (L09).
    lint_min_words: int = Field(default=20, ge=0)
    ## @brief Referencias relativas prohibidas en los apuntes (L06), por idioma.
    lint_relative_refs: dict[str, list[str]] = {
        "es": ["como vimos", "como se vio", "como hemos visto", "como se mencionó", "como dijimos",
               "en el apartado anterior", "en la sección anterior", "en el capítulo anterior", "la figura", "el siguiente apartado"],
        "gl": ["como vimos", "como se viu", "no apartado anterior", "na sección anterior", "a figura"],
        "en": ["as we saw", "as seen above", "as mentioned earlier", "in the previous section", "the figure", "see above"],
    }
    ## @brief Títulos genéricos prohibidos entre encabezados (L08), comparados en minúsculas.
    lint_generic_titles: list[str] = ["introducción", "introduccion", "notas", "resumen", "varios", "otros",
                                      "contenido", "generalidades", "introduction", "notes", "summary", "misc", "other"]
    ## @brief Patrones de metadiscurso (L11).
    lint_metadiscourse: list[str] = ["en este capítulo veremos", "en este capitulo veremos", "a continuación veremos",
                                     "en esta sección", "in this chapter we will", "in this section we"]
    ## @brief Solapamiento mínimo (difflib) para considerar que un fragmento nuevo sustituye a uno antiguo (D10).
    chunk_remap_overlap: float = Field(default=0.5, ge=0.0, le=1.0)
    ## @brief Longitud mínima de la explicación de una pregunta generada (V3): lo bastante larga para enseñar.
    question_explanation_min_chars: int = Field(default=150, ge=1)
    ## @brief Longitud máxima de la explicación (V3): didáctica pero no excesiva.
    question_explanation_max_chars: int = Field(default=600, ge=1)
    ## @brief Palabras significativas que la explicación debe aportar más allá del enunciado y la respuesta (V7).
    question_explanation_min_new_words: int = Field(default=6, ge=0)
    ## @brief Frases prohibidas en enunciados, opciones y explicaciones (V5, QG-2/QG-4).
    question_banned_phrases: list[str] = ["según el texto", "segun el texto", "en el fragmento", "como se menciona",
                                          "según el fragmento", "todas las anteriores", "ninguna de las anteriores",
                                          "according to the text", "all of the above", "none of the above"]
    ## @brief Máximo de preguntas activas por fragmento al pedir «generar más».
    question_max_active_per_chunk: int = Field(default=8, ge=1)
    ## @brief Intentos automáticos de fix_question antes de retirar una pregunta rechazada por el revisor.
    verify_fix_rounds: int = Field(default=1, ge=0, le=5)
    ## @brief Preguntas máximas por trabajo fix_question cuando vienen de una verificación (de una marca del usuario va 1).
    # @note Cada llamada gasta ~12,7k tokens de entrada aunque el payload sea pequeño: corregir en lote es lo que más ahorra.
    verify_fix_batch: int = Field(default=6, ge=1, le=20)
    ## @brief Marcas pendientes necesarias para crear verify_flagged (H7).
    flag_batch_size: int = Field(default=5, ge=1)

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
    # @details EmbeddingClient retira las barras finales y añade /api/embed u /v1/embeddings según embedding_api.
    embedding_base_url: str = "http://127.0.0.1:11435"
    ## @brief Formato del servicio de embeddings: ollama (/api/embed) u openai (/v1/embeddings) (C3).
    embedding_api: str = "openai"
    ## @brief Prefijos de tarea del modelo. embeddinggemma-2 usa el mismo prefijo de similitud para ambos lados (tarea simétrica).
    embedding_prefix_query: str = "task: sentence similarity | query: "
    embedding_prefix_document: str = "task: sentence similarity | query: "
    ## @brief Selecciona el modelo remoto de embeddings.
    # @details Sus vectores deben ser compatibles con embedding_dim y los índices del almacén.
    embedding_model: str = "google/embeddinggemma-2"
    ## @brief Fija el número de componentes de los vectores y del esquema vectorial.
    # @details Las respuestas remotas con otra longitud se rechazan y dejan contenido pendiente de
    # vectorización.
    # @note Cambiarlo no convierte los vectores ni las tablas existentes.
    embedding_dim: int = 768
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
    ## @brief Limita los caracteres de contexto de cada fragmento vecino (anterior y posterior).
    generation_neighbor_chars: int = Field(default=1200, ge=0, le=10000)
    ## @brief Limita los caracteres de la introducción del encabezado padre aportada como contexto.
    generation_parent_intro_chars: int = Field(default=600, ge=0, le=10000)
    ## @brief Tokens de fragmento por pregunta objetivo: target_count = clamp(round(tokens / valor), 1, máximo).
    question_tokens_per_q: int = Field(default=150, ge=1)
    ## @brief Techo de target_count por tanda de generación.
    question_max_per_chunk: int = Field(default=5, ge=1, le=50)
    ## @brief Limita las preguntas pendientes por tanda de reintentos de vectorización.
    # @details Admite de 1 a 500 preguntas por lote, sin fijar un intervalo temporal.
    embedding_retry_batch: int = Field(default=100, ge=1, le=500)
    ## @brief Fragmentos por petición cuando se vectorizan en bloque (`reindex-embeddings --embed`).
    # @note En CPU, embeddinggemma-2 da ~2 fragmentos/s: una petición con 32 ya tarda ~20 s y con 96 supera EMBEDDING_TIMEOUT_S (30).
    embedding_batch: int = Field(default=8, ge=1, le=64)

    ## @brief Recupera la ruta validada de la base SQLite bajo data_dir.
    # @param self Configuración que aporta la raíz del almacén a data_path.
    # @return Path absoluto de flashback.db, aunque el archivo no exista.
    # @exception UnsafePathError Si el destino escapa de la raíz o hay enlaces simbólicos bajo ella.
    @property
    def db_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "flashback.db")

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
