# Revisión de marcas y métricas del Core

## Trabajo `verify_flagged`

Perfil `verify`, prioridad `priority_manual`. El `input` contiene exactamente:

```json
{
  "questions": [{
    "id": "uuid", "statement": "...", "answer": "...",
    "distractors": ["..."], "explanation": "...",
    "fragment": {"chunk_id": 1, "heading_path": "...", "content": "...", "language": "es"}
  }],
  "flag_ids": ["uuid"]
}
```

Cada pregunta aparece una sola vez; puede haber varias marcas para una pregunta. La salida contiene exactamente:

```json
{"items": [{"id": "uuid", "user_right": true, "c": "wrong_answer"}], "journal_entry": "..."}
```

Debe aparecer cada id de pregunta exactamente una vez. `user_right` es booleano; `c` es nulo si es falso y, si es verdadero, uno de `wrong_answer`, `ambiguous`, `ungrounded`, `bad_distractor`, `bad_explanation`. `journal_entry` es una cadena no vacía de hasta 600 caracteres. Una entrega ya aceptada es idempotente. Los veredictos sobre preguntas que ya no esperan el resultado se ignoran.

`force_flag_batch(session, settings) -> Job | None`, en `flashback_core.services.flag_review`, agrupa las marcas pendientes elegibles incluso por debajo del umbral. El llamador controla la transacción. `POST /admin/flags/review-now` lo ejecuta y devuelve `{"job_id": número | null}`.

## Funciones para la UI

En `flashback_core.services.quality`:

- `quality_metrics(session) -> list[dict]`: métricas por modelo, id y versión de plantilla de generación. `ok_rate`, `invalid_rate` y `user_right_rate` son proporciones entre 0 y 1, o `None` si no hay denominador. Las marcas se atribuyen a la ejecución que generó la pregunta; las importadas sin ejecución no integran ese desglose.
- `flag_overview(session, settings) -> dict`: pendientes sin lote, tamaño del lote, aceptadas, rechazadas y hasta 20 preguntas retiradas recientes con categoría conocida.
- `reviewer_backend(session) -> dict | None`: `backend` y `model` de la última ejecución del perfil `verify`.
- `coverage_overview(session, settings) -> list[dict]`: fragmentos vigentes cubiertos y sin cubrir por asignatura, con tokens estimados (`len(texto) // 4`) y tokens cubiertos.
- `review_stats(session, settings, days=30) -> dict`: repasos diarios en la zona del usuario, proporción de aciertos, media de recuperabilidad FSRS disponible para preguntas activas y hasta 20 preguntas con al menos tres repasos ordenadas por tasa de fallos. Las tasas de repaso usan la ventana indicada; la recuperabilidad es una instantánea actual.

Los endpoints JSON administrativos correspondientes son `GET /admin/quality`, `GET /admin/flags`, `GET /admin/stats/coverage` y `GET /admin/stats/reviews?days=30`.

## Marcas con tipo (`kind`)

`POST /flags` acepta `kind` (opcional, por defecto `wrong`): `wrong` (pregunta o respuesta errónea: oculta la pregunta y entra en los lotes `verify_flagged`) o `explanation` («Mejorar la explicación»: la pregunta sigue activa, no pasa por el revisor y se encola un trabajo `improve_explanation` de prioridad manual, sin duplicar si ya hay uno pendiente). Cuando el resultado se aplica, la marca pasa a `accepted`. Un valor distinto devuelve 422. El campo es aditivo: una app que no lo envía se comporta como antes. Los recuentos y las tasas de calidad solo cuentan marcas `wrong`.

## Verificación y corrección del grafo

Los trabajos del grafo (`extract_nodes`, `judge_nodes`, `verify_nodes`, `adopt_stub`, `link_parents`, `node_question`) y su estado están descritos en
[GRAFO.md](GRAFO.md). Aquí, los contratos de los que verifican o corrigen.

**`verify_nodes`** (perfil `verify`, prompt `nodes.verify@2`). Entrada: `{"fragment": {"chunk_id", "heading_path", "content", "language", "background_before", "background_after"} | null, "nodes": [{"id", "name", "claim", "semantic_type", "provenance", "evidence": [{"kind", "quote"}]}]}`.
Sin fragmento (padres adoptados `inferred`/`external`), la evidencia son los claims y citas de sus hijos (`{"kind": "child", "claim", "quote"}`). Salida: `{"items": [{"id", "v": "ok" | "bad", "c": categoría | null}], "journal_entry"}`,
con cada id exactamente una vez; `ok` exige `c` nula y `bad` exige una de `unsupported`, `not_self_contained`, `multiple_ideas`, `trivia`, `wrong_type`, `other`. El claim se juzga contra el fragmento y su contexto contiguo (no contra la cita) y la notación LaTeX no cuenta.

**`judge_nodes`**. Entrada: `{"items": [{"id", "candidate": {"name", "claim", "semantic_type", "subjects"}, "neighbors": [{"id", "name", "claim", "semantic_type", "similarity"}]}]}`.
Salida: `{"items": [{"id", "verdicts": [{"neighbor_id", "v": "same" | "distinct" | "detail_of" | "parent_of" | "contradicts"}]}], "journal_entry"}`, un veredicto por vecino. `same` descarta el nodo nuevo; `distinct` crea una arista `related`.

**`adopt_stub`**. Entrada: `{"stubs": [{"stub": {"id", "name"}, "children": [{"name", "claim", "quote"}], "section": {"chunk_id", "heading_path", "content"} | null}], "allow_external", "language"}`.
Salida: `{"items": [{"id", "result": "text" | "inferred" | "external" | "none", "claim", "semantic_type", "quote"}], "journal_entry"}`. `text` exige una `quote` literal de la sección del propio stub (el Core la comprueba y degrada a `none` si no figura); `inferred` y `external` llevan `quote` nula; `none` lleva todo nulo.

**`fix_question`** corrige en lote las preguntas que rechazó una misma verificación (`VERIFY_FIX_BATCH`); las marcas del usuario van en lotes de 1 con `"origin": "flag"`.
Entrada: `{"fragment", "questions": [{"id", "statement", "answer", "distractors", "explanation", "length_bias", "category"}], "verifier_note", "round"}`, donde `category` es la del verificador para esa pregunta y
`verifier_note` es su `journal_entry` sobre el lote entero (el verificador no da un motivo por pregunta). Salida: `{"items": [{"id", "result": "fixed" | "unfixable", "question": {...} | null}], "journal_entry"}`.
Las corregidas de un mismo lote se re-verifican juntas, en un único `verify_questions`; una corrección que agota sus intentos retira su pregunta.

**RV-5** exige que la explicación aporte el porqué. Desde `qv.verify@3` puede apoyarse en conocimiento general correcto del dominio si no contradice el fragmento ni cambia la respuesta.

### Salud del grafo

`flashback_core.services.graph_health.graph_stats(session) -> dict` calcula solo con SQL las métricas de forma, procedencia, bloqueo, preguntas atascadas y coste en tokens; ver [GRAFO.md](GRAFO.md#salud-del-grafo).
`GET /admin/graph` (rol `admin`) devuelve el mismo diccionario, `flashback-core graph stats` lo imprime y `/ui/graph` lo muestra. Los cocientes son `null` si no hay denominador. Las preguntas «atascadas» son las `pending_verification` sin trabajo de verificación ni de generación o corrección pendiente en su fragmento (`verification.waiting_questions`).
