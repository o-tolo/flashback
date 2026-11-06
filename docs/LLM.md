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
- Campos del backend o del perfil: `model`, `effort` (`minimal`…`xhigh`), `timeout_s`, `context_size`, `executable` (ruta de la CLI si el PATH de systemd no la incluye; suele estar en `~/.local/bin`).
- Ejemplo: `deploy/worker-profiles.codex.example.yaml`. Copiarlo a `~/.config/flashback/worker-profiles.codex.yaml`.
- Cambio de modo: `deploy/switch-worker-profile.sh codex|local [--restart]` reescribe `WORKER_PROFILES_FILE` en `worker.env` (necesita `worker-profiles.codex.yaml` y `worker-profiles.local.yaml` en `~/.config/flashback/`).
- Medido el 2026-11-06 con `gpt-6.1-terra`: 9–11 s por trabajo de generación (el modelo local tardaba ~67 s). Con el mismo modelo generando y verificando, el verificador no es independiente; úsese otro modelo en `verify` si importa la calidad.
- La salud del backend solo se registra al arrancar el Worker; no impide reclamar trabajos.
