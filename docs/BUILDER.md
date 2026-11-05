# Constructor de apuntes

## Flujo y estados

El Core selecciona `identity`, `synthesis` o `integrate`; el usuario puede forzar el modo. Identidad copia un Markdown conforme sin LLM. Síntesis inventaría unidades base, planifica por identidad, selecciona referencias, redacta en orden, verifica y repara. Integración revisa el documento existente con las fuentes nuevas. Las fuentes originales son inmutables.

Los estados son `queued`, `inventory`, `planning`, `outline_ready`, `refs`, `writing`, `linting`, `verifying`, `fixing`, `ready`, `failed` y `cancelled`. Con aprobación habilitada, síntesis e integración se detienen en `outline_ready` antes de redactar. Los resultados crean el siguiente trabajo en la misma transacción, sin bucle de fondo. La clave `(build_id, step, step_key)` hace idempotente el encadenado. Los trabajos usan `PRIORITY_MANUAL`; `verify_notes` usa el perfil `verify` y los demás el perfil `build`.

La cancelación falla los trabajos pendientes con `cancelado` y solicita la cancelación de los reclamados; un resultado tardío se acepta sin avanzar el build. Un trabajo que agota intentos falla el build; `retry-step` reinicia el trabajo fallido. El cierre ingiere el Markdown y encola generación cuando `GENERATION_REQUIRE_CONFIRMATION` está apagado y el lint no es `error`.

## Contrato Core ↔ Worker

Los objetos de entrada siguientes reciben además `journal`, que añade el router de trabajos. Todas las salidas llevan `journal_entry` no vacío. Las identidades son enteros de `source_units`, salvo el `id` de sección, que es una cadena. Los esquemas JSON exactos de salida viven en `services/schemas.py`.

| Tipo y clave | Entrada | Salida, además de `journal_entry` |
| --- | --- | --- |
| `build_inventory`, `w<n>` | `build_id`, `units: [{id, heading_path, content, tokens}]`, `language` | `units: [{id, concepts: [string], summary}]` |
| `build_outline`, `r<n>` o `b<k>` | `build_id`, `inventories: [{unit_id, heading_path, tokens, concepts, summary}]`, `missing_unit_ids: null|[id]`, `round`, `structure`, `language`, `title_hint` | `topics: [{title, objective, unit_ids, prerequisites, needs_reference, reference_hints}]`, `discarded: [{unit_id, reason, duplicate_of?}]` |
| `build_refs`, `t<i>` | `build_id`, `topic: {title, objective, reference_hints}`, `candidates: [{unit_id, heading_path, content}]` | `selected: [{unit_id, reason}]` |
| `build_section`, `t<i>` | `build_id`, `topic: {index, title, objective, prerequisites}`, `base_units: [{id, heading_path, content}]`, `reference_units: [{id, heading_path, content}]`, `glossary`, `previous_titles`, `structure`, `language`, `existing_markdown: null|string` | `markdown`, `defines`, `gaps`, `conflicts`, `used_units` |
| `build_integrate`, `i0` | `build_id`, `existing_index: [{heading_path, first_300_chars, tokens}]`, `new_units: [{id, heading_path, tokens, concepts, summary}]`, `language` | `classifications: [{unit_id, class, section_path?, note?}]`, `new_topics: [{title, objective, unit_ids}]` |
| `verify_notes`, `s<i>.<ronda>` | `build_id`, `sections: [{id, heading_path, markdown, units: [{id, heading_path, content}]}]`, `language` | `sections: [{id, v, c, q}]` |
| `build_fix`, `s<i>.<ronda>` | `build_id`, `heading_path`, `markdown`, `lint_issues: [{id, severity, message}]`, `reviewer_quotes`, `reviewer_categories`, `units: [{id, heading_path, content}]`, `language` | `markdown` |

`structure` es `preserve` o `free`; con una base se propone `preserve`, con varias `free`. Los motivos de descarte son `duplicate_of`, `non_content` y `out_of_scope`; `duplicate_of` requiere el identificador de la unidad duplicada. Las clases de integración son `nuevo`, `amplía`, `cubierto` y `contradice`. En verificación `v` es `ok` o `bad`, `c` contiene categorías `unsupported`, `omission`, `error` o `unclear`, y `q` contiene hasta tres citas de doce palabras como máximo, solo con `bad`.

El Core rechaza identidades no entregadas. El esquema debe contabilizar todas las unidades base; las que falten se repreguntan y finalmente se colocan en «Material sin clasificar». La redacción recibe texto íntegro, no resúmenes. Las secciones se crean una a una y se reparan hasta el límite configurado; si persiste un problema, el build termina con avisos. El informe debe recoger unidades usadas y descartadas, conflictos, huecos, veredictos, lint, tiempos y tokens. La procedencia relaciona las secciones con las unidades de fuente.

## API HTTP

Todas las operaciones requieren rol `admin`; los errores siguen C6 (`error: {code, message, details}`).

- `POST /courses/{slug}/builds`: `{source_ids, mode?, structure?, title?, language?}`; responde 201 con `{id, mode, status}`.
- `GET /courses/{slug}/builds`: lista los builds de la asignatura.
- `GET /builds/{id}`: estado, progreso por trabajos, esquema e informe.
- `POST /builds/{id}/cancel`, `/retry-step` y `/approve`: cancelación, reintento y aprobación.
- `PUT /builds/{id}/outline`: edición del esquema en `outline_ready`, con validación por identidad.

## Integración

La integración requiere un Apunte generado y vigente y al menos una Fuente que todavía no figure en un build terminado de ese Apunte. Admite una selección compuesta únicamente por referencias nuevas. Las bases nuevas se inventarían y `build_integrate` clasifica cada unidad exactamente una vez. Una clasificación `amplía` o `contradice` debe apuntar a una sección del índice entregado; cada unidad `nuevo` debe asignarse a un único tema nuevo. Las unidades `cubierto` no originan redacción. Si el índice excede `BUILD_OUTLINE_MAX_TOKENS`, FTS selecciona las secciones candidatas; el modelo sigue tomando la decisión.

Cada sección afectada se redacta con su Markdown anterior y el texto íntegro de las unidades nuevas, después se verifica y repara igual que en síntesis. Los temas nuevos se añaden al documento. Una integración compuesta solo por referencias busca candidatos para cada sección con contenido; únicamente las secciones con referencias seleccionadas se revisan. El informe recoge clasificaciones, veredictos, conflictos y huecos. La procedencia anterior se conserva y se amplía, y las unidades de las Fuentes nuevas se marcan con `integrated_build_id`. El cierre reingiere el mismo archivo y documento para reutilizar la conciliación de fragmentos y preguntas.

## Funciones de servicio

Las funciones reciben una sesión SQLAlchemy; salvo que se indique otra cosa, el llamador confirma la transacción. `settings` es la configuración del Core y `embedder` admite `None` cuando se puede diferir la vectorización.

- `create_build(session, course, source_ids, settings, mode=None, structure=None, title=None, language=None) -> NoteBuild`: valida y crea el build en `queued`.
- `start_build(session, build, settings, embedder=None) -> NoteBuild`: ejecuta identidad o encola el primer paso.
- `propose_mode(session, course, sources, settings) -> str`: propone el modo a partir de las Fuentes seleccionadas.
- `outline_coverage(outline, base_unit_ids) -> list[int]`: enumera las unidades sin asignar ni descartar.
- `update_outline(session, build, outline) -> NoteBuild`: comprueba formato, cobertura e identidades y sustituye el esquema en `outline_ready`.
- `approve_outline(session, build, settings, embedder=None)`: valida el esquema e inicia los siguientes trabajos.
- `cancel_build(session, build)`: cancela el build, falla los trabajos pendientes y solicita cancelar los reclamados.
- `retry_step(session, build) -> Job`: reencola el paso fallido sin crear otro trabajo.
- `advance(session, job, output, settings, embedder) -> dict`: encadena el resultado validado dentro de la transacción del Worker.

Las respuestas de detalle y de las operaciones sobre un build incluyen `steps`, agrupados por paso con total, completados, fallidos y progreso de cada trabajo. La lista devuelve `{builds: [...]}`. `PUT /builds/{id}/outline` recibe directamente `{topics, discarded}`; la aprobación vuelve a validar la cobertura e identidad antes de avanzar. En integración se asignan las unidades clasificadas como `nuevo`, `amplía` o `contradice`; las `cubierto` ya están contabilizadas por su clasificación. Para conservar la sección original, las entradas del esquema mantienen sin cambios `section_path`, `existing_markdown` y `reference_only`, y el título de las secciones existentes.

## Configuración

`BUILD_WINDOW_TOKENS` (6000), `BUILD_OUTLINE_MAX_TOKENS` (60000), `BUILD_TOPIC_MAX_INPUT_TOKENS` (40000), `BUILD_REF_CANDIDATES` (15), `BUILD_REF_MAX_TOKENS` (15000), `BUILD_PLAN_ROUNDS` (2), `BUILD_FIX_ROUNDS` (2) y `BUILD_REQUIRE_OUTLINE_APPROVAL` (false) controlan el constructor. También intervienen `PRIORITY_MANUAL` y `GENERATION_REQUIRE_CONFIRMATION`.

## Decisiones

- Una integración que solo añade referencias puede omitir una fuente base nueva; las secciones existentes proporcionan los temas que amplían esas referencias.
- Las claves de sección `s<i>` usan el índice del tema en el esquema del build y no la ruta textual, para mantener estable la identidad durante la reparación.
