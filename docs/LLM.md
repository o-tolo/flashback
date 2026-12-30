# Servidor LLM (fuera del repositorio)

El contenedor `llama-server` vive en `qwen36-turboquant-docker/` (receta de
despliegue de Qwen3.6-35B-A3B IQ4_XS con `llama-cpp-turboquant`) y **no forma
parte de este repositorio**. El puerto `127.0.0.1:8080` solo lo usa el Worker;
el resto del sistema ve el modelo a través de la cola del Core.

## Verificación H1 (2026-11-04, RTX 3060 12 GiB)

- Con el contenedor sin modificar, `response_format: json_schema` y
  `chat_template_kwargs: {"enable_thinking": true}` funcionan **a la vez**: la
  respuesta trae `message.content` (JSON válido para el esquema) y
  `message.reasoning_content`. No hizo falta cambiar el contenedor.
- `/tokenize` y `/health` disponibles.
- `docs/llm-doctor-api.py` (copia de `scripts/doctor-api.py` de la carpeta del
  contenedor) comprueba las tres cosas: `python3 docs/llm-doctor-api.py [url]`.
- Prueba de humo: 640 tokens de salida con razonamiento en 21 s (~30 tok/s en
  una petición corta). La línea base completa del usuario (≈40 tok/s de salida,
  ≈140 tok/s de entrada) se compara en el informe de H6.


## Usar Codex en lugar del modelo local (modo de pruebas)

Para probar la aplicación sin esperar a la GPU, los tres perfiles del Worker (`generate`, `build`, `verify`) pueden usar `codex_cli` (suscripción de ChatGPT). Es un modo explícito: **el contenido de los apuntes sale del equipo**.

- Los perfiles `generate` y `build` solo aceptan `codex_cli` con `allow_external: true` (en el backend o en el perfil); `verify` lo admite siempre.
- Campos del backend o del perfil: `model`, `effort` (`minimal`…`xhigh`), `timeout_s`, `context_size`, `executable` (ruta de la CLI si el PATH de systemd no la incluye; suele estar en `~/.local/bin`), `transport` (`default` = websocket de Codex; `http` = proveedor propio por HTTP/SSE con el mismo inicio de sesión) y `stream_idle_timeout_s` (silencio máximo del flujo con `transport: http`; por defecto 60).
- Ejemplo: `deploy/worker-profiles.codex.example.yaml`. Copiarlo a `~/.config/flashback/worker-profiles.codex.yaml`.
- Cambio de modo: `deploy/switch-worker-profile.sh codex|local [--restart]` reescribe `WORKER_PROFILES_FILE` en `worker.env` (necesita `worker-profiles.codex.yaml` y `worker-profiles.local.yaml` en `~/.config/flashback/`).
- Medido el 2026-11-06 con `gpt-6.1-terra`: 9–11 s por trabajo de generación (el modelo local tardaba ~67 s). Con el mismo modelo generando y verificando, el verificador no es independiente; úsese otro modelo en `verify` si importa la calidad.
- La salud del backend solo se registra al arrancar el Worker; no impide reclamar trabajos.
- **Generaciones desbocadas (2026-11-09).** Con `gpt-6.1-terra` unos 3 de cada ~80 trabajos de generación no terminaban: Codex abría el turno, recibía el primer mensaje a los ~3 s y seguía emitiendo texto sin cerrar (miles de fragmentos, frente a ~330 en una ejecución normal de unos 1,4 KB). Se reprodujo fuera del Worker con el prompt real de un trabajo (2 de 3 ejecuciones en paralelo; después 2 de 23 en serie), así que depende del contenido y del azar, no del Worker ni de la red. Mitigación inicial: `timeout_s` corto en `generate` (75 s) para abortar y reintentar el trabajo, que casi siempre termina a la segunda (5-25 s). `timeout_s` por perfil sobrescribe el del backend.
- Al agotar el tiempo, o si Codex falla, el error del trabajo incluye los tipos de evento recibidos y las últimas líneas del registro de Codex (`RUST_LOG=info`, sobrescribible con `CODEX_RUST_LOG`). Antes se descartaba todo el `stderr`.
- Con `transport: http` el registro de Codex contiene un evento por fragmento (`response.output_text.delta`), útil para ver si un proceso lento avanza o está parado. Con el websocket por defecto solo se registra el final de la respuesta.
- **Paralelismo (2026-11-11).** `concurrency: N` en un perfil (1 a 16, por defecto 1) lanza N plazas, cada una con su propio ciclo de reclamar y ejecutar. Pensado para backends externos como Codex; con un modelo local suele no compensar (comparten GPU). El Core ya reparte cada trabajo una sola vez (reserva atómica). Con Codex, 3 plazas rindieron ~2 veces más que 1 (de ~12 a ~24 trabajos de verificación por minuto) a costa de gastar la cuota antes.
- **Caché del prompt y directorio de trabajo (2026-11-20).** Cada llamada de Codex envía ~12k tokens fijos (instrucciones y herramientas propias de Codex) aunque el contenido sea pequeño. Esa parte solo se reutiliza de la caché si el directorio de trabajo de la llamada es el mismo: con un directorio temporal distinto por llamada (comportamiento anterior) `cached_input_tokens` era 0. Ahora el backend trabaja en `~/.cache/flashback/codex-cwd` (`workdir:` en el backend o el perfil; `random` restaura el comportamiento anterior). Medido en 12 llamadas reales de `node_question` con el porcentaje de cuota que informa Codex (`x-codex-primary-used-percent`): +4 puntos con directorio aleatorio frente a +2–3 con el fijo; la caché acierta en ~58 % de las llamadas. `ChatResult` registra `tokens_cached` y `tokens_reasoning`.
- Si Codex avisa de que se agotó la cuota, solo se pausan las plazas de ese perfil hasta la hora indicada; los demás perfiles siguen.
- La lista `avoid` de un trabajo de generación se recalcula al reclamarlo e incluye las preguntas del propio fragmento y las pendientes de verificar, no solo las activas.
- **Causa de las generaciones desbocadas (2026-11-11).** Con `RUST_LOG=codex_api::sse::responses=trace` el registro de Codex incluye el texto de cada fragmento. En un caso capturado el modelo escribía bien el JSON hasta el tercer distractor y luego emitía **espacios y tabuladores sin fin** (2900 y 2850 en 55 s) en lugar de la coma siguiente. El esquema de salida no puede prohibir el espacio en blanco entre elementos (Codex sí respeta `maxLength` y `maxItems`, pero no ayudan aquí). Frecuencia medida: 17 de 117 intentos con el prompt v2 (14,5 %) y 79 de 494 con el v1 (16 %), sin relación con el tamaño de la entrada, la cantidad de preguntas pedidas ni el contenido; solo en `generate_questions`.
- **Guarda** (`StreamWatch` en `worker/flashback_worker/backends/codex_cli.py`): con `transport: http` el Worker lee el registro mientras Codex trabaja y, si hay `runaway_whitespace` (200 por defecto, 0 lo desactiva) caracteres en blanco seguidos, mata el proceso y repite la llamada dentro del mismo trabajo (`runaway_retries`, 2 por defecto) sin gastar un intento del Core. Aborta a los ~5-10 s en lugar de esperar al límite de tiempo. Si tras los reintentos sigue desbocándose, el trabajo falla con «salida desbocada» y la última salida en el mensaje. Solo funciona con `transport: http` (con el websocket por defecto no hay texto en el registro).
- `timeout_s` de `generate` baja a 40 s: lo normal tarda 5-25 s (máximo observado 22,5 s en generar, 9,9 s en corregir y 10 s en mejorar explicaciones).
- Para medir el efecto tras una tanda: `select outcome, count(*) from generation_runs where kind='generate_questions' and started_at > '<fecha>' group by 1`; antes 14,5 % de `error`.

