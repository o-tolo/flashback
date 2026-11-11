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

