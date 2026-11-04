# Preguntas de prueba para Flashback (IA)

El paquete incluye:

- `flashback-ia-preguntas.json`: 51 preguntas MCQ con respuesta correcta, **cinco distractores**, explicación y UUID estables.
- `flashback-ia-preguntas.md`: versión legible de todas las preguntas.
- `apuntes_inteligencia_artificial.md`: copia del Markdown proporcionado (material de referencia).
- `importar-preguntas-ia.py`: importador idempotente para **Flashback Core**, sin LLM ni worker.

Distribución: capítulo 1: 7; capítulo 2: 8; capítulo 3: 7; capítulo 4: 6; capítulo 5: 7; capítulo 6: 9; capítulo 7: 5; capítulo 8: 2.

## Importar para probar la app

Con los archivos del ZIP descomprimidos en `~/flashback/`, el Core **detenido**, las migraciones hechas y el entorno Python del Core instalado:

```bash
cd ~/flashback/core
export DATA_DIR="$HOME/flashback/demo-data"  # o TU carpeta de pruebas existente

# 1. Comprobación sin cambios
.venv/bin/python ../importar-preguntas-ia.py \
  --source ../apuntes_inteligencia_artificial.md \
  --bank ../flashback-ia-preguntas.json

# 2. Importación real
.venv/bin/python ../importar-preguntas-ia.py \
  --source ../apuntes_inteligencia_artificial.md \
  --bank ../flashback-ia-preguntas.json --apply
```

Luego arranca Core como de costumbre (`DATA_DIR` debe seguir apuntando al **mismo** directorio):

```bash
.venv/bin/uvicorn flashback_core.main:app --host 127.0.0.1 --port 8000
```

Abre la app, conecta con el token `review` y pulsa **Sincronizar**; aparecerá la asignatura `Inteligencia Artificial — Demostración` con las preguntas nuevas. Su estado FSRS se crea sin intervención del worker.

Si ya tienes una asignatura de demostración con otra fuente, el importador **no la sobrescribe**. El identificador usado es `inteligencia-artificial-demo`, separado de una posible asignatura real.

## Importante

- Requiere una base de datos migrada (`alembic upgrade head`) y las dependencias del Core, incluida `sqlite-vec`. El propio script **no instala dependencias**.
- No altera ni resetea estados FSRS de preguntas previamente importadas: al repetirlo, verifica el contenido y omite las existentes.
- No es una importación HTTP remota: debe ejecutarse **en el servidor donde reside `DATA_DIR`**, con acceso al Core instalado. No lo ejecutes mientras el servidor Core esté escribiendo.
- No activa la generación automática. El origen de las preguntas es el texto proporcionado; son preguntas de prueba redactadas manualmente, no generadas por el worker.
- El Markdown contiene referencias relativas a imágenes que no se adjuntaron en este paquete; las preguntas se redactaron para no depender de esas imágenes.
- La fuente textual mezcla castellano y gallego. Las preguntas se han escrito en castellano preservando los conceptos del documento.
