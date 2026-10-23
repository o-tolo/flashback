## @file config.py
# @brief Define la configuración del núcleo, su validación y las rutas del almacenamiento.
# @details Settings interpreta variables de entorno y expone opciones de ingesta, generación, cola y estudio.
# get_settings mantiene la instancia compartida por proceso; las rutas derivadas se comprueban al
# consultarlas.

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


## @brief Centraliza la configuración del núcleo y sus valores por defecto.
# @details Pydantic convierte los valores de entorno a los tipos declarados y aplica los límites de Field.
# El validador posterior comprueba la reserva de distractores, la zona horaria y los umbrales FSRS.
# @note Los nombres de entorno coinciden con los campos, sin prefijo ni distinción de mayúsculas;
# get_settings conserva una instancia compartida hasta invalidar su caché o reiniciar el proceso.
class Settings(BaseSettings):
    """Toda clave tunable vive aquí (tabla 1.7 de la spec). Nada literal en código."""

    ## @brief Configura cómo se leen las variables de entorno.
    # @details env_prefix vacío permite usar nombres como DATA_DIR; case_sensitive=False admite diferencias de
    # caja.
    # Esta asignación controla BaseSettings y no representa una opción de negocio persistida.
    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)

    ## @brief Establece la raíz del almacenamiento persistente.
    # @details Ruta pathlib.Path con valor inicial ./data, relativo al directorio de ejecución.
    # Las propiedades de rutas delegan en data_path para resolverla y comprobar sus destinos.
    # @note La declaración del campo no crea directorios ni valida por sí sola los enlaces simbólicos.
    data_dir: Path = Path("./data")

    ## @brief Fija el tamaño orientativo mínimo para fusionar secciones.
    # @details Se expresa en tokens estimados a partir de aproximadamente cuatro caracteres por token; el
    # valor inicial es 150.
    # La ingesta lo usa al agrupar secciones compatibles, sin imponer un mínimo a todos los fragmentos.
    chunk_min_tokens: int = 150
    ## @brief Marca el objetivo máximo al dividir secciones Markdown.
    # @details El valor inicial de 700 usa la misma estimación de tokens que chunk_min_tokens.
    # La división respeta bloques Markdown; un bloque indivisible puede superar el objetivo.
    # @note No existe un límite Field ni una comprobación cruzada entre ambos tamaños en Settings.
    chunk_max_tokens: int = 700

    ## @brief Determina el umbral de descarte automático por duplicidad.
    # @details Similitud coseno sin unidades, inicialmente 0.88; el descarte requiere superarla estrictamente.
    # Las similitudes que no la superan pueden pasar al juez según dedup_judge_threshold.
    dedup_drop_threshold: float = 0.88
    ## @brief Determina cuándo se solicita un juicio de duplicidad.
    # @details Similitud coseno mínima inclusiva, inicialmente 0.78, cuando no procede el descarte automático.
    # El campo es float y no declara límites Field ni orden relativo frente al umbral de descarte.
    dedup_judge_threshold: float = 0.78
    ## @brief Controla el muestreo de auditorías de calidad de preguntas generadas.
    # @details Se compara random.random() con este valor; 0.25 representa una probabilidad esperada del 25 %.
    # No garantiza una proporción exacta por lote ni declara validación del intervalo de probabilidad.
    judge_qa_sampling: float = 0.25

    ## @brief Define la duración de la reserva de un trabajo.
    # @details Minutos añadidos a la hora UTC al reclamar o renovar mediante heartbeat; el valor inicial es 5.
    # La caducidad habilita la recuperación del trabajo al reclamar otra tarea.
    # @note Una reserva vencida no basta para rechazar un resultado; también se valida su contenido y
    # procedencia.
    lease_minutes: int = 5
    ## @brief Limita las reclamaciones consumidas antes de fallar por caducidad.
    # @details El valor inicial es 3 y se compara con Job.attempts al recuperar reservas vencidas.
    # Una reclamación incrementa el contador; liberar voluntariamente devuelve ese intento.
    job_max_attempts: int = 3

    ## @brief Limita las preguntas nuevas estrenadas en el día local.
    # @details Entero entre 0 y 10000, con valor inicial 20; se cuentan preguntas cuya primera respuesta
    # histórica cae ese día.
    # El plan descuenta el uso global ya registrado, incluso al seleccionar solo ciertos cursos o grupos.
    # @note Cero permite planificar únicamente repasos de preguntas ya estrenadas.
    new_questions_per_day: int = Field(default=20, ge=0, le=10000)
    ## @brief Limita el número total de repasos planificables por día local.
    # @details Entero entre 1 y 10000, inicialmente 50; incluye los primeros repasos y las repeticiones de una
    # pregunta.
    # El plan resta los eventos ReviewLog del día, además de aplicar la cuota específica de preguntas nuevas.
    daily_question_budget: int = Field(default=50, ge=1, le=10000)
    ## @brief Define la meta diaria de repasos usada para medir progreso.
    # @details Entero entre 1 y 10000, inicialmente 20; el seguimiento diario y la racha usan esta cantidad de
    # respuestas.
    # La meta es independiente del presupuesto máximo daily_question_budget que utiliza la planificación.
    daily_review_goal: int = Field(default=20, ge=1, le=10000)
    ## @brief Conserva la antigua meta de sesión basada en minutos.
    # @details Valor histórico de 20 minutos mantenido en la configuración por compatibilidad.
    # No interviene en la meta actual por repasos, la planificación ni el cálculo de la racha.
    # @note Modificar SESSION_GOAL_MINUTES no cambia el comportamiento actual del estudio.
    session_goal_minutes: int = 20
    ## @brief Selecciona la zona horaria para delimitar los días de estudio.
    # @details Nombre IANA, inicialmente Europe/Madrid, comprobado mediante ZoneInfo al validar Settings.
    # Las cuotas diarias y las rachas respetan sus cambios de offset; los instantes persistidos se expresan en
    # UTC.
    user_timezone: str = "Europe/Madrid"

    ## @brief Fija la frontera inferior para valorar un acierto como easy.
    # @details Tiempo de respuesta en milisegundos, inicialmente 4000; el acierto debe quedar estrictamente
    # por debajo.
    # El validador exige 0 <= fsrs_fast_ms <= fsrs_slow_ms; un fallo se valora again con independencia del
    # tiempo.
    fsrs_fast_ms: int = 4000
    ## @brief Fija la frontera superior para valorar un acierto como hard.
    # @details Tiempo de respuesta en milisegundos, inicialmente 12000; hard requiere superarlo estrictamente.
    # Los aciertos entre ambas fronteras, incluidos sus extremos, reciben good; se valida el orden de los
    # umbrales.
    fsrs_slow_ms: int = 12000

    ## @brief Fija la reserva máxima de respuestas incorrectas por pregunta.
    # @details Entero mayor o igual que 1, inicialmente 5; la opción correcta no cuenta como distractor.
    # La validación cruzada exige que la reserva alcance distractors_shown.
    distractors_stored: int = Field(default=5, ge=1)
    ## @brief Fija cuántos distractores se presentan en cada repaso.
    # @details Entero mayor o igual que 1, inicialmente 3, adicional a la respuesta correcta.
    # Debe ser menor o igual que distractors_stored; los servicios comprueban que el contenido MCQ permita el
    # repaso.
    distractors_shown: int = Field(default=3, ge=1)

    ## @brief Comprueba la coherencia de los campos relacionados de Settings.
    # @details Se ejecuta después de la conversión y validación individual de Pydantic. Exige reserva
    # suficiente de distractores,
    # una clave de zona horaria válida y conocida, y umbrales de respuesta no negativos y ordenados.
    # @param self Instancia actual del modelo o servicio que ejecuta el método.
    # @return La misma instancia Settings validada, sin modificar sus campos.
    # @exception ValueError Si faltan distractores almacenados, la zona horaria es inválida o desconocida,
    # o no se cumple 0 <= fsrs_fast_ms <= fsrs_slow_ms.
    # @note Durante la construcción de Settings, Pydantic incorpora estos fallos a ValidationError.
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
    # @details Booleano inicialmente False; permite reconocer fragmentos equivalentes según normalize_text al
    # reingerir.
    # El hash global de Document sigue usando el Markdown íntegro en UTF-8, aunque esta opción esté activa.
    hash_normalized: bool = False

    ## @brief Asigna la prioridad de cola a las solicitudes manuales.
    # @details Entero sin unidades, inicialmente 10; la cola atiende primero el número mayor.
    # Con los valores por defecto, estas solicitudes preceden a auditorías y generación masiva.
    priority_manual: int = 10
    ## @brief Asigna la prioridad de cola a las auditorías automáticas.
    # @details Entero sin unidades, inicialmente 5, utilizado para trabajos de jueces de calidad y duplicidad.
    # La cola ordena en sentido descendente y desempata por antigüedad del trabajo.
    priority_judge: int = 5
    ## @brief Asigna la prioridad de cola a la generación masiva.
    # @details Entero sin unidades, inicialmente 0; los valores por defecto sitúan estas tareas tras las
    # manuales y los jueces.
    # No se exige que el orden relativo entre las tres prioridades se mantenga al configurarlas.
    priority_bulk: int = 0

    ## @brief Configura la dirección HTTP del servicio de embeddings.
    # @details URL inicialmente http://gpu-pc:11434; EmbeddingClient retira barras finales y añade /api/embed.
    # La configuración conserva una cadena y no comprueba la disponibilidad remota al construir Settings.
    embedding_base_url: str = "http://gpu-pc:11434"
    ## @brief Selecciona el modelo remoto de vectorización.
    # @details Identificador inicialmente jina-embeddings-v5-text-small, enviado en cada solicitud de
    # embeddings.
    # El modelo debe producir vectores compatibles con embedding_dim y con los índices del almacén.
    embedding_model: str = "jina-embeddings-v5-text-small"
    ## @brief Establece el número de componentes de cada vector.
    # @details Entero inicialmente 1024, compartido por la validación de respuestas remotas y el esquema
    # vectorial.
    # Los vectores cuya longitud difiere se rechazan y quedan pendientes de vectorización.
    # @note Cambiar este valor no convierte automáticamente los vectores ni las tablas ya existentes.
    embedding_dim: int = 1024
    ## @brief Configura el tiempo de espera HTTP de vectorización.
    # @details Segundos pasados a httpx, inicialmente 30.0; el campo es float sin cota Field declarada.
    # Los fallos HTTP del cliente permiten conservar contenido pendiente y reintentar la vectorización más
    # tarde.
    embedding_timeout_s: float = 30.0
    ## @brief Limita el tamaño de los materiales subidos.
    # @details Bytes, con mínimo 1 y valor inicial 10000000, equivalentes a 10 MB decimales.
    # El límite se aplica a la carga recibida, sin interpretar la cantidad como caracteres ni tokens.
    max_upload_bytes: int = Field(default=10_000_000, ge=1)
    ## @brief Limita el Markdown aceptado como artefacto generado.
    # @details Bytes de la codificación UTF-8, con mínimo 1 y valor inicial 1000000.
    # Los servicios de artefactos lo aplican a resúmenes documentales y al cuaderno de síntesis del curso.
    max_artifact_bytes: int = Field(default=1_000_000, ge=1)
    ## @brief Limita los enunciados recientes enviados como ejemplos que evitar.
    # @details Entero entre 0 y 1000, inicialmente 20; la selección procede de preguntas recientes del
    # documento.
    # Cero omite esta lista de ejemplos en el contexto de generación.
    generation_avoid_recent: int = Field(default=20, ge=0, le=1000)
    ## @brief Limita las preguntas similares buscadas para evitar repeticiones.
    # @details Entero entre 0 y 100, inicialmente 10; la búsqueda vectorial se restringe al curso del
    # documento.
    # Solo se consulta si hay vector de origen y el límite es distinto de cero.
    generation_avoid_similar: int = Field(default=10, ge=0, le=100)
    ## @brief Acota el contexto tomado de cada fragmento vecino.
    # @details Caracteres por vecino anterior o posterior, entre 0 y 10000, inicialmente 1200.
    # Estos textos acompañan al fragmento de generación; cero elimina ambos contextos, sin alterar su
    # contenido fuente.
    generation_background_chars: int = Field(default=1200, ge=0, le=10000)
    ## @brief Limita una tanda de reintentos de vectorización de preguntas.
    # @details Número de preguntas pendientes, entre 1 y 500, inicialmente 100.
    # Controla el trabajo por lote del servicio de embeddings diferidos, sin fijar un intervalo temporal.
    embedding_retry_batch: int = Field(default=100, ge=1, le=500)

    ## @brief Obtiene la ruta validada de la base de datos SQLite.
    # @details Resuelve bitacora.db bajo data_dir mediante services.paths.data_path y comprueba la pertenencia
    # al almacén.
    # @param self Instancia actual del modelo o servicio que ejecuta el método.
    # @return Path absoluto del archivo bitacora.db; no exige que ya exista.
    # @exception UnsafePathError Si el recorrido contiene un enlace simbólico bajo la raíz o el destino escapa
    # de ella.
    # @note La propiedad calcula la ruta en cada acceso; no crea ni abre la base de datos.
    @property
    def db_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "bitacora.db")

    ## @brief Obtiene la ruta validada de la configuración de dispositivos.
    # @details Resuelve devices.conf bajo data_dir con las comprobaciones de almacenamiento de
    # services.paths.data_path.
    # @param self Instancia actual del modelo o servicio que ejecuta el método.
    # @return Path absoluto de devices.conf, utilizado por la autorización de clientes.
    # @exception UnsafePathError Si el recorrido contiene un enlace simbólico bajo la raíz o el destino escapa
    # de ella.
    # @note Consultar esta propiedad no crea, lee ni modifica el archivo de dispositivos.
    @property
    def devices_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "devices.conf")

    ## @brief Obtiene la raíz validada de los directorios de cursos.
    # @details Resuelve courses bajo data_dir y delega la comprobación del destino en
    # services.paths.data_path.
    # Los servicios construyen desde ella las rutas de materiales y proyecciones de cada curso.
    # @param self Instancia actual del modelo o servicio que ejecuta el método.
    # @return Path absoluto del directorio courses, exista o no en disco.
    # @exception UnsafePathError Si el recorrido contiene un enlace simbólico bajo la raíz o el destino escapa
    # de ella.
    # @note La propiedad no crea el directorio ni carga los cursos persistidos.
    @property
    def courses_dir(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "courses")


## @brief Devuelve la configuración compartida del proceso.
# @details La primera llamada construye Settings con sus valores por defecto y las variables de entorno
# disponibles.
# El decorador lru_cache reutiliza la instancia en las llamadas siguientes sin volver a leer el entorno.
# @return Instancia Settings validada y almacenada en la caché de esta función.
# @exception ValidationError Si Pydantic no puede convertir un valor o no se cumplen los límites y validadores
# de Settings.
# @note Los cambios posteriores del entorno requieren get_settings.cache_clear() o reiniciar el proceso;
# se comparte el mismo objeto mutable entre los consumidores de la configuración.
@lru_cache
def get_settings() -> Settings:
    return Settings()
