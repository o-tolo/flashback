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
