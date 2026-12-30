# Contrato Core–Mobile v1

Para entender el recorrido antes de consultar los DTO, empieza por la
[guía del Core](GUIA_DEL_CORE.md) y el [mapa del código](MAPA_DEL_CODIGO.md).

El Core conserva FSRS y el historial autoritativo. El móvil mantiene una réplica
parcial lógica y una outbox persistente. No copia SQLite ni solicita al Core
cada conjunto de preguntas. Esta entrega no incluye cliente móvil ni FSRS local.

## Autenticación y compatibilidad

Cabecera `X-Device-Token` de `devices.conf`. `review` y `admin` pueden descargar
catálogo, enviar reseñas y consultar planificación/estadísticas. `sync` permite
subir apuntes; `worker` solo opera su cola. La administración requiere `admin`.
401: token ausente/desconocido; 403: rol insuficiente; 422: validación.
Los DTO efectivos se publican en OpenAPI autenticado (`/openapi.json`).

`protocol_version=1` en las páginas de réplica. El cursor incluye la versión,
época de BD y huella de parámetros. Un cambio incompatible exige bootstrap.
Todos los instantes de esta API son ISO 8601 con UTC (`Z` o `+00:00`).

## Descarga inicial

`GET /sync/bootstrap?limit=100`, seguido de `cursor=<next_cursor>` mientras
`has_more=true`. Límite 1–500; cursor hasta 2048 caracteres. Cada página contiene:

```json
{
  "protocol_version": 1,
  "records": [
    {
      "entity": "question",
      "id": "12345678-1234-5678-1234-567812345678",
      "revision": 19,
      "deleted": false,
      "data": {
        "id": "12345678-1234-5678-1234-567812345678",
        "course_id": 1,
        "type": "mcq",
        "payload": {
          "statement": "¿Cuántas aristas tiene un árbol con n vértices?",
          "answer": "n-1",
          "distractors": ["n", "n+1", "2n"],
          "explanation": "Un árbol es conexo y acíclico."
        },
        "status": "active",
        "state": {
          "stability": 0.0,
          "difficulty": 0.0,
          "due": null,
          "state": "new",
          "reps": 0,
          "lapses": 0,
          "last_review": null,
          "unlocked_at": null,
          "last_correct": null
        },
        "prerequisite_question_ids": ["7d9f0c1e-0a53-4a77-9c2e-1d6f1c5a0b11"],
        "attention": null
      }
    }
  ],
  "next_cursor": "<cursor opaco devuelto por el servidor>",
  "has_more": false,
  "changes_cursor": "<cursor para GET /sync/changes>",
  "daily_usage": {
    "local_date": "2026-10-19",
    "reviews_today": 0,
    "new_answered_today": 0,
    "daily_budget_remaining": 50,
    "new_budget_remaining": 20
  },
  "parameters": {
    "scheduler_version": "flashback-fsrs-5-v1",
    "weights": [0.2121, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912],
    "desired_retention": 0.9,
    "user_timezone": "Europe/Madrid",
    "new_questions_per_day": 10000,
    "daily_question_budget": 10000,
    "daily_review_goal": 20,
    "distractors_shown": 3,
    "selection_version": "weighted-finish-v4",
    "offline_rescheduling": false
  },
  "generated_at": "2026-10-19T12:00:00Z"
}
```

El ejemplo de contenido ilustra los DTO; los cursores se copian literalmente de
respuestas reales, no se construyen en cliente. Los
[ejemplos HTTP ejecutados](test-results/mobile-api-examples.json) incluyen páginas
bootstrap, lote offline, confirmaciones, deltas, plan, overview/racha y worker.
Los genera `test_core_e2e.py` contra SQLite real. El
[OpenAPI efectivo](test-results/core-openapi.json) se obtiene de la ruta autenticada.

**Grafo (G7, selección v3).** La app no conoce el grafo de conceptos: cada pregunta trae solo
sus prerrequisitos ya resueltos.

| Campo | Significado |
| --- | --- |
| `prerequisite_question_ids` | Ids de las preguntas **activas** de las que depende (AND). El Core aplana los padres sin artefacto activo (stub, nodo sin pregunta, pregunta suspendida o retirada): se mira a *sus* padres. Lista vacía = sin prerrequisitos. |
| `attention` | `inferred` o `external` (el nodo no tiene cita textual) o `conflict` (contradice a otro nodo); `null` si no. Se retira sola cuando llega evidencia textual. |
| `state.unlocked_at` | Instante UTC del **primer acierto**; monótono (no se revierte aunque después se falle). `null` si nunca se acertó. |
| `state.last_correct` | Resultado de la última respuesta canónica, o `null`. |

Un `prerequisite_question_ids` o un `attention` que cambia publica una revisión nueva de la pregunta afectada, igual que
una respuesta. Un id que no esté en la réplica (pregunta retirada, no repasable o aún no descargada) se trata como
desbloqueado. Las respuestas que llegan tarde adelantan `unlocked_at`: la reconciliación es el mínimo.

Las otras entidades son `course` (id, slug, name, description, review_group_id,
tags, created_at, updated_at) y `review_group` (id, name, weight, enabled,
created_at, updated_at). Las referencias pueden aparecer en una página posterior:
la descarga inicial se activa al terminar todas las páginas y reconciliar deltas.

El watermark se fija en la primera página. Todas las páginas reconstruyen las
últimas versiones confirmadas anteriores a ese watermark. Una actualización o
baja concurrente permanece en el feed para la siguiente fase. Incluso una página
vacía puede tener `has_more=true` si se filtraron bajas o MCQ no repasables.

## Deltas y reconciliación

`GET /sync/changes?cursor=<changes_cursor>&limit=100`. Misma estructura de página.
Continuar con `next_cursor` y guardar el cursor después de aplicar la página
localmente en una transacción. `has_more=false` indica que se alcanzó el snapshot
confirmado de esa petición, no que ya no pueda haber cambios posteriores.

Un registro es reemplazo completo o tombstone:

```json
{"entity":"question","id":"12345678-1234-5678-1234-567812345678","revision":25,"deleted":true,"data":null}
```

Clave local `(entity,id)`. Aplicar solo revisiones mayores que la ya aplicada;
conservar también la revisión de las bajas. No duplicar por `revision` como
clave de pregunta. Suspensión, payload inválido o estado ausente producen baja;
reactivación produce alta completa con el mismo UUID y revisión superior.
El feed incluye cambios de cursos, tags, grupos y estado FSRS, además de borrados.
Las escrituras y su snapshot se confirman atómicamente mediante triggers SQLite.

Errores de cursor:

| HTTP | detail.code | Acción |
| --- | --- | --- |
| 400 | invalid_cursor / cursor_required | Conservar outbox; iniciar bootstrap |
| 410 | cursor_obsolete | Conservar outbox; sustituir réplica mediante bootstrap |
| 422 | validación de parámetros | Corregir petición; no avanzar cursor |

400/410 incluyen `bootstrap_required=true`. v1 conserva el feed completo y no
caduca cursores por tiempo. Restaurar un backup exige renovar época/secreto antes
de reconectar clientes; la guía operativa describe el procedimiento.

## Outbox de reseñas

`POST /reviews`, lote de 1–500. UUID inmutable generado por el cliente; su contenido
también es inmutable. El timestamp conserva la hora original de la respuesta:

```json
{"reviews":[{"id":"87654321-4321-8765-4321-876543218765","question_id":"12345678-1234-5678-1234-567812345678","correct":true,"elapsed_ms":6000,"reviewed_at":"2026-10-18T22:30:00Z"}]}
```

`correct` es booleano estricto; `elapsed_ms`, entero 0–86 400 000. Fecha JSON como
string ISO 8601 con zona obligatoria; no se admiten Unix timestamps numéricos;
se admite desde 2000-01-01 hasta hora del Core + 5 minutos. Fechas anteriores y
futuras anómalas requieren corregir el reloj y reenviar. No hay versión local de
pregunta obligatoria: editar texto no invalida por sí mismo una respuesta offline.

```json
{"outcomes":[{"review_id":"87654321-4321-8765-4321-876543218765","status":"applied","acknowledged":true,"retryable":false,"reason":null}]}
```

| status | acknowledged | Regla |
| --- | --- | --- |
| applied | true | Log y replay confirmados; retirar de outbox |
| duplicate | true | Mismo UUID/contenido ya confirmado; retirar |
| unknown_question | true | No existe estado aceptable; archivar rechazo definitivo |
| conflict | false | Conservar y presentar conflicto; no reenviar automáticamente |

`uuid_payload_mismatch` identifica UUID con contenido distinto. El primer contenido
aceptado nunca se sobrescribe. `legacy_before_checkpoint` identifica estado antiguo
no reconstruible: el Core conserva progreso/logs y rechaza instantes anteriores o
iguales al checkpoint. Reseñas posteriores continúan desde ese estado preservado.
Una pregunta suspendida que conserva estado acepta reseñas sin reactivarse.
Dentro del lote, un UUID rechazado tampoco puede cambiar de contenido en otra
entrada. Repetir el rechazo idéntico conserva su motivo. Los rechazos sin log no
reservan UUID entre peticiones; el cliente debe conservar siempre su contenido
original y archivar los rechazos definitivos.

Resultados semánticos parciales comparten un commit: todas las entradas aceptadas
y sus replays se confirman juntas. 422 de esquema no escribe nada. 503 con
`detail={code:storage_unavailable,retryable:true}` confirma cero entradas; reintentar
el lote completo. Si se pierde la respuesta HTTP, reenviar todos los UUID. Un 409
`scheduler_version_unavailable` rechaza el lote completo sin confirmación; requiere
reparar compatibilidad del servidor y conservar la outbox.

Tras recibir confirmaciones, descargar deltas hasta reconciliar el estado Core.
Reproducción por `(reviewed_at UTC,id)`, con rating persistido y versión del
planificador; el orden de subida no altera el resultado final. No calcular ni
sobrescribir FSRS desde el móvil. `received_at` se conserva solo en el Core.

## Funcionamiento offline

La réplica incluye correcta, distractores y explicación porque el usuario responde
offline. Es un sistema personal; el snapshot no protege la solución como un examen.
El cliente elige exactamente `distractors_shown` distractores distintos de la lista,
añade la correcta y baraja; asigna IDs de opción estables dentro de ese snapshot.

Excluir localmente preguntas con respuestas pendientes de sincronizar. Conservar
el estado descargado hasta reconciliar; no se garantiza replanificación dinámica
exacta durante varios días sin Core. No se implementa FSRS en TypeScript aquí.
Una baja recibida elimina la pregunta del catálogo, pero nunca su respuesta
pendiente: primero debe enviarse o archivarse su resultado definitivo.

## Grupos y selección diaria

`GET /review-groups` devuelve un array de grupos. `GET /review-groups/{id}` devuelve
uno. Admin crea con POST y reemplaza con PUT: `{name,weight,enabled}`. Peso positivo
finito; nombre único. `PUT /courses/{slug}/review-group` recibe `{group_id}`.
`DELETE /review-groups/{id}?reassign_to=<id>` reasigna cursos antes de borrar; sin
destino devuelve 409 si hay cursos. General id=1 es destino por defecto y no se
elimina. Los tags de asignatura son independientes de los grupos.

`GET /questions/due` es diagnóstico/uso online. Parámetros repetibles
`course_slugs`, `group_ids`; `limit=1..500`, `mode=auto|manual`. Sin filtros se
incluyen todos los grupos habilitados. Manual exige filtros explícitos y puede
incluir grupos deshabilitados. Filtro desconocido: 404; petición inválida: 422.
El cliente puede construir el mismo conjunto desde su catálogo y parámetros.

Reglas **weighted-finish-v4** (v3, v2 y v1 siguen disponibles con `SELECTION_VERSION`; v1 y v2 ignoran el grafo; v3 no
enfría). Un APK anterior rechaza v4 con `ProtocolException`: instalar primero la app y después actualizar el Core.
**v4, enfriamiento:** una pregunta no nueva con `state.last_review` posterior a `ahora − 24 h` (ventana deslizante) está
*enfriada*: no entra en la fase de vencidas ni en la de nuevas y solo rellena el presupuesto restante, tras ambas, sin gastar
el cupo de nuevas; dentro de cada grupo salen de la `last_review` más antigua a la más reciente (desempate: hash del id y
id). Es el único cambio sobre v3 y no añade campos al feed:

1. Excluir preguntas no activas, inválidas o sin estado, y due futuro. `new` exige
   estado new, reps=0, last_review=null. Vencidas: las demás con due <= ahora.
   **v3, bloqueo:** una pregunta *nueva* queda excluida mientras alguna de sus
   `prerequisite_question_ids` presente en el catálogo tenga `state.unlocked_at = null`. Solo afecta a las nuevas: una
   contestada ya estuvo desbloqueada. No depende del curso ni del grupo del prerrequisito.
   **v3, propagación del fallo:** si la **última** respuesta de un hijo fue incorrecta (`last_correct = false`) y el
   prerrequisito inmediato no se ha repasado después (`last_review` ausente o anterior a la del hijo; a igualdad cuenta como
   repasado), ese prerrequisito es elegible aunque su `due` sea futuro. Solo el inmediato, nunca abuelos; un prerrequisito
   nuevo no cuenta; FSRS no cambia. No se ordena por impacto ni por número de descendientes.
2. **Cupos diarios opcionales**: por defecto valen 10000 (el máximo admitido), es decir, no hay
   límite y la sesión solo la acota el tamaño que pide el usuario. Si se bajan:
   presupuesto `daily_question_budget - reviews_today`. Cada log aceptado consume
   una presentación contestada; no se usa tiempo de sesión. Nuevas disponibles:
   `new_questions_per_day - new_answered_today`; cuenta primeras respuestas de cada
   UUID de pregunta por día local, no intentos ni descargas.
3. Consumir vencidas antes de nuevas. Para repartir grupos, cada grupo genera
   eventos `k/weight`, k=1,2,..., ordenados por cociente y después ID entero.
   Consultar el evento de índice cero `ordinal(local_date) + reviews_today
   + posición`. Ordinal gregoriano: 0001-01-01 = 1. El desplazamiento unitario por
   día evita saltar siempre los mismos turnos cuando el cupo de nuevas limita
   el tamaño efectivo del plan. Los pesos son
   racionales de su representación decimal; no aplicar redondeo diario a cuotas.
4. Solo participan grupos que aún tengan candidatos en la fase actual. Si un
   grupo se agota, su cupo se redistribuye inmediatamente entre los restantes.
5. Dentro del grupo evitar repetir el curso anterior cuando haya alternativas;
   entre alternativas ordenar por R ascendente, due ascendente y, en v2, el SHA-256
   hexadecimal del UUID textual (UTF-8) y el UUID; v1 usaba course_id en lugar del hash,
   lo que hacía salir las nuevas curso a curso. El hash mezcla asignaturas sin depender de IDs.
   `R = (1 + (19/81)*elapsed_days/stability)^(-0.5)` es la recuperabilidad del
   FSRS propio actual; estabilidad <=0 da R=0. Elapsed se limita a >=0 y sin
   last_review se usa 0. Nuevas se ordenan solo por el desempate de la versión (v2: hash del UUID). No actualizar FSRS local.

`app/services/planning.py` es la referencia ejecutable; los fixtures
`tests/fixtures/planning_v1.json` proporcionan secuencias concretas para una futura
implementación TypeScript. El salto eficiente del prefijo calcula primero
`floor(index*weight/suma_pesos)` eventos por grupo y selecciona los restantes por
el menor siguiente cociente; necesita como máximo G+1 iteraciones.

Con pesos 99:1 y una posición diaria, el grupo pequeño recibe una posición cada
100 días con candidatos estables. Se evita la inanición por redondeo incluso
cuando su cuota ideal diaria es menor de uno. Cambios de candidatos/pesos alteran
el reparto, sin tocar preguntas ni estado FSRS.

Cada página sync incluye `daily_usage` del snapshot de esa petición. El cliente
usa el valor de su última reconciliación y suma respuestas pendientes locales;
para nuevas cuenta solo la primera respuesta local de una pregunta descargada
como nueva. Con varios dispositivos desconectados los cupos son provisionales.
El Core acepta reseñas válidas aunque se exceda la cuota y publica los contadores
canónicos. En un nuevo día offline, los contadores conocidos del día anterior
no se reutilizan; la planificación FSRS exacta de varios días sigue aplazada.

La respuesta online incluye `questions`, `generated_at`, `local_date`, `timezone`,
contadores y `group_quotas`. Cada pregunta contiene id, course_slug, group_id,
type, statement, options[{id,text}], correct_option_id, explanation, due, is_new
y retrievability. IDs de opciones son índices en ese snapshot, sin persistencia.

## Estadísticas y racha

`GET /stats/overview` devuelve calculated_at, local_date, timezone, global,
courses[], groups[] y daily_usage. Los bloques métricos incluyen:

| Campo | Definición canónica |
| --- | --- |
| active / suspended / stale | Preguntas con ese status, válidas o no |
| reviewable | MCQ activa con payload y estado válidos |
| new | Repasable con estado new, reps=0 y sin last_review |
| due | Repasable ya programada, due no nulo <= calculated_at |
| reviews_today | Logs aceptados cuyo reviewed_at cae en el día local |
| questions_reviewed_today | UUID de pregunta distintos en esos logs |
| states | Conteos new/learning/review/relearning de repasables |
| coverage | total_chunks, covered_chunks, uncovered_chunks, ratio |

Due expresa backlog antes de cupos e incluye grupos deshabilitados. Cobertura
cuenta chunks vigentes de documentos presentes con al menos una pregunta
repasable ligada al chunk; manuales sin chunk no cubren fragmentos. Ratio 0 con
cero chunks. El desglose de reseñas sigue curso/grupo actual. Todo procede de un
único snapshot confirmado; el móvil no sustituye estos contadores canónicos por
una suma de su catálogo parcial.

`GET /stats/streak` devuelve streak, active_days_streak, timezone, goal,
today_reviews, goal_met_today, local_date y calculated_at. Goal usa
`DAILY_REVIEW_GOAL=20` reseñas por defecto. Hoy todavía incompleto mantiene la
racha terminada ayer; una jornada intermedia sin meta corta la racha.
`active_days_streak` cuenta días con al menos una reseña y puede ser distinto.
Fechas por USER_TIMEZONE y reviewed_at original, incluidos DST y subidas tardías.
Elapsed mide la respuesta de una pregunta; no representa minutos de una sesión.

## Operación del catálogo (admin)

Cursos: POST /courses, PUT /courses/{slug}, DELETE /courses/{slug}. Slug inmutable;
PUT recibe name, description y tags. Leer cursos/tags requiere review/admin;
crear/actualizar/borrar requiere admin. Tags: GET/POST /tags y GET/PUT/DELETE
/tags/{id}. Borrar etiqueta elimina asociaciones, no cursos ni historial.
Borrar curso devuelve 409 si tiene datos o archivos sin indexar. Si está vacío,
archiva su carpeta en DATA_DIR/archive y lo elimina del catálogo.

`PUT /admin/questions/{uuid}/status` recibe `{status:"active"|"suspended"}`.
Suspender conserva FSRS/logs y retira el vector; restaurar exige origen vigente,
MCQ válida y ausencia de juicios negativos pendientes. Para éstos se usa
`POST /admin/judge-decisions/{id}/revert`. `DELETE /admin/questions/{uuid}` solo
permite preguntas sin progreso, reseñas ni decisiones; de otro modo devuelve 409.
Todos esos cambios aparecen en los deltas como alta completa o tombstone.

Subida `POST /courses/{slug}/documents`, multipart file, material_type=note por
defecto; roles sync/admin. Filename relativo POSIX con extensión .md; se permiten
subcarpetas. Rechaza absolutos, `..`, `.`, barras inversas, drives y symlinks dentro
de DATA_DIR. Texto UTF-8, máximo MAX_UPLOAD_BYTES=10000000; exceso 413 y texto/ruta
inválidos 422. Rescan es únicamente POST /admin/rescan. Nombre/descripción de
course.yaml se incorporan con ese rescan manual; tags/grupos siguen en SQLite.

`GET /courses/{slug}/coverage` añade chunks[{id,document_id,ordinal,heading_path,
active_questions}] a las métricas de cobertura. `POST /generation` con
`{document_ids:[1,2]}` confirma manualmente generación de esos documentos; IDs
desconocidos/desaparecidos se omiten según el contrato previo. Lote 1–500 IDs
positivos; repetidos o jobs ya pendientes no duplican trabajo.
`POST /courses/{slug}/documents/{id}/generate-more?n=K` solicita hasta K trabajos
de fragmentos (1–100), primero huecos y menor cobertura. No garantiza K MCQ
aceptadas; el resultado depende de worker/validación/dedup. Doc ajeno al curso: 404.

## Contrato Core–Worker conservado

Rol worker/admin, sin GPU ni inferencia dentro del Core:

| Ruta POST | Cuerpo | Resultado/semántica |
| --- | --- | --- |
| /jobs/claim | `{worker_id}` | `{job:null}` o job; lease e intento; mayor prioridad/FIFO |
| /jobs/{id}/heartbeat | `{worker_id}` | Renueva solo al dueño; 409 si no procede |
| /jobs/{id}/release | `{worker_id}` | Devuelve pending sin consumir intento; 409 si no procede |
| /jobs/{id}/result | `{worker_id,result}` | Resultado tardío aceptado; done repetido devuelve already_done |

Worker_id no vacío, máximo 120 caracteres. Job incluye id,type,course_id,chunk_id,
payload,priority,attempts,lease_expires_at (formato histórico UTC sin offset).
Los DTO/temporalidad del worker se conservan; los timestamps móviles nuevos sí
expresan zona. Origen invalidado devuelve 409. Resultado inválido devuelve 422
sin altas parciales y marca failed; el mismo job admite resultado corregido.

Generate_chunk conserva payload content (FOCUS), heading_path y language. Añade
background_before/background_after (vecinos truncados) y avoid (AVOID: enunciados
recientes del documento y similares del curso si ya hay vectores). Los campos
nuevos son aditivos. Result recibe `{questions:[{statement,answer,distractors,
explanation}]}`. Jueces reciben los payloads previos; devuelven verdict/reasoning.

Encolado de artefactos también manual: POST
/courses/{slug}/documents/{id}/summarize y POST /courses/{slug}/scratchpad.
Summarize_document recibe document_id,content,content_hash,base_revision,language; el hash se
valida al aplicar el resultado. Update_scratchpad recibe scratchpad anterior y
summaries[{document_id,content}], base_revision y source_versions[{artifact_id,revision}].
Result es `{markdown:"..."}` o `{text:"..."}`;
si llegan ambos deben coincidir. Texto UTF-8 no vacío, máximo
MAX_ARTIFACT_BYTES=1000000. El worker no elige rutas.

El Core guarda el resultado en SQLite y proyecta después del commit a
output/summaries/{document_id}/summary.md o output/scratchpad/course.md. Un fallo de
disco conserva dirty/error y el resultado válido; GET /admin/integrity/artifacts
diagnostica y POST /admin/integrity/artifacts/repair reintenta tras reinicio.
Las proyecciones de preguntas tienen endpoints equivalentes /projections.
Un resultado con base/fuentes obsoletas o anterior a otro ya aplicado devuelve
409 e invalida el job, conservando el último contenido. Reencolar manualmente
para regenerar desde el snapshot actual. Esto no rechaza un lease tardío cuyo
snapshot siga vigente. Artefactos antiguos sin productor conocido exigen nuevo
encolado para reemplazarse. Una reversión dedup evita volver a suspender la misma
pareja/versiones de payload durante un reintento de embeddings.

Embeddings apagados/malformados dejan pendientes; no bloquean repaso. Se reintentan
por lotes al recibir generación válida y con POST /admin/embeddings/retry?limit=100
(1–500, admin). Se aplican las mismas bandas de dedup y se conserva el historial
de preguntas suspendidas. CHUNKS pendientes se reintentan en subida/rescan manual.
Ningún escaneo, inferencia o generación se ejecuta por un watcher o al arrancar.

### Fuentes (H5)

- `POST /courses/{slug}/sources`: multipart con `file` y `role` (`base` o `reference`), rol `sync` o `admin`. Devuelve metadatos y `outcome` (`created` o `duplicate`). Una fuente sin capa de texto se conserva con `extract_status: rejected`, sin unidades, e incluye `error.code: no_text_layer` y avisos.
- `GET /courses/{slug}/sources`: lista `sources` con metadatos, avisos y número de unidades; rol `review` o `admin`.
- `GET /sources/{id}?offset=0&limit=50`: metadatos y unidades paginadas; rol `review` o `admin`.
- `DELETE /sources/{id}`: archiva el original y elimina la fuente y sus unidades; rol `sync` o `admin`.

Los errores de este contrato tienen formato `{"error":{"code":"...","message":"...","details":{}}}`. Se admiten `.md`, `.txt` y `.pdf`; `unsupported_media`, `invalid_role` y `source_too_large` son códigos estables, este último con HTTP 413. El alta no crea un apunte.
