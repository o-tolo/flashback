# Spike S4: Codex como revisor

Comprobado el 6 de noviembre de 2026 con `codex --version` (`codex-cli 0.166.0`), `codex exec --help`, `codex --help` y `codex login status` (autenticado con ChatGPT). La ayuda confirma `--sandbox read-only`, `--model`, `--skip-git-repo-check`, `--ephemeral`, `--ignore-user-config`, `--ignore-rules`, `--output-schema`, `--output-last-message`, `--json` y el prompt `-` por stdin. La opción global `-a never` desactiva las aprobaciones. `login status` comprueba la autenticación, sin garantizar que una llamada al modelo vaya a funcionar.

El backend ejecuta desde un directorio temporal vacío, con rutas temporales absolutas para el esquema y la respuesta, esta invocación (el modelo se toma del perfil):

```sh
codex -a never exec --sandbox read-only --model "$MODEL" \
  --skip-git-repo-check --ephemeral --ignore-user-config --ignore-rules \
  --output-schema "$SCHEMA" --output-last-message "$RESULT" --json - < "$PROMPT"
```

El prompt real se pasa por stdin y el esquema es el `output_schema` del trabajo. El Worker valida también el JSON recibido; un fallo del proceso, un timeout o una salida inválida provocan un fallo reintentable. Se toma `input_tokens` y `output_tokens` de `turn.completed` cuando la CLI los informa. No se estima un coste sin datos de facturación. El sandbox de Codex es de solo lectura; el directorio temporal evita cargar el repositorio como directorio de trabajo. Los fragmentos enviados a Codex salen a un servicio externo.

Ejemplo de configuración, con plazo y ventana ajustables al modelo elegido:

```yaml
backends:
  codex:
    type: codex_cli
profiles:
  verify:
    backend: codex
    model: gpt-5.1-codex-mini
    timeout_s: 300
    context_size: 128000
```

Se intentó un lote sintético con dos preguntas sobre grafos y BFS, una con respuesta correcta y otra que decía incorrectamente que BFS usa una pila. Se usó el backend anterior, modelo `gpt-5.1-codex-mini` y timeout de 30 s. Terminó con código 1 en aproximadamente 0,25 s, antes de obtener respuesta o consumo de tokens. Una reproducción con el mismo comando y un esquema mínimo mostró `failed to initialize in-process app-server client: Read-only file system (os error 30)`. El sandbox de este entorno impide inicializar el cliente de Codex; no se pudo medir latencia de inferencia, tokens ni coste, ni evaluar el veredicto. Queda pendiente ejecutar el lote fuera de este sandbox; tampoco se han realizado los tres lotes del spike original del plan.

Para repetir el lote desde la raíz del repositorio, con las dependencias del Worker instaladas:

```sh
PYTHONPATH=worker python - <<'PY'
import time
from flashback_worker.backends.codex_cli import CodexCLIBackend
from flashback_worker.handlers.verify_flagged import prepare

fragment = {"chunk_id": 1, "heading_path": ["Grafos"], "language": "es",
            "content": "Un grafo contiene vértices conectados por aristas. BFS visita primero los vértices a distancia uno y después los de distancia dos, usando una cola."}
data = {"questions": [
    {"id": 1, "statement": "¿Qué conecta las aristas de un grafo?", "answer": "Vértices",
     "distractors": ["Colas", "Niveles"], "explanation": "Las aristas conectan vértices.", "fragment": fragment},
    {"id": 2, "statement": "¿Qué estructura usa BFS?", "answer": "Pila",
     "distractors": ["Cola", "Árbol"], "explanation": "BFS utiliza una pila.", "fragment": fragment}],
    "flag_ids": [1, 2], "journal": ""}
schema = {"type": "object", "additionalProperties": False, "required": ["items", "journal_entry"],
          "properties": {"items": {"type": "array", "items": {"type": "object", "additionalProperties": False,
              "required": ["id", "user_right", "c"], "properties": {"id": {"type": "integer"},
              "user_right": {"type": "boolean"}, "c": {"enum": [None, "wrong_answer", "ambiguous", "ungrounded", "bad_distractor", "bad_explanation"]}}}},
              "journal_entry": {"type": "string"}}}
start = time.monotonic()
result = CodexCLIBackend("gpt-5.1-codex-mini", timeout_s=30).chat(
    prepare(data)[1], schema, {}, False, lambda *_: None, lambda: False)
print(result.text, "segundos:", time.monotonic() - start,
      "tokens entrada:", result.tokens_in, "tokens salida:", result.tokens_out)
PY
```

## Resultado de la ejecución real (6 de noviembre de 2026)

Ejecutado fuera del sandbox de Codex, con el mismo script anterior y el modelo `gpt-6.1-terra` (el que usa el usuario en su cuenta; no se ha comparado con uno más económico). Datos sintéticos, sin contenido del usuario.

- Veredictos correctos: la pregunta 1 (respuesta acertada) ⇒ `user_right=false`; la pregunta 2 («BFS usa una pila») ⇒ `user_right=true`, categoría `wrong_answer`, con la salida validada por el esquema.
- Tiempo: **4,6 s** para un lote de 2 preguntas.
- Tokens: **14 889 de entrada** y 68 de salida, casi todo es contexto fijo del propio CLI (instrucciones del sistema de Codex), no el lote. Un lote de 5 preguntas con fragmentos largos costará poco más; el coste por lote es sobre todo ese contexto base.
- Solo se ejecutó **1** lote (el plan pide 3 reales, de preguntas y de secciones de apuntes): falta medir lotes con preguntas generadas por el modelo local y el coste real en la cuenta del usuario.
