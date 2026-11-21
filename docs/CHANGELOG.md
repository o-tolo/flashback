# Registro de cambios

Una entrada por hito ejecutado (las nuevas arriba). Cada entrada lista las
decisiones tomadas, los elementos *Propuesto* convertidos en *Decidido* por la
ejecución y las dependencias nuevas con su justificación.

## Mapa del grafo: niveles, estado de estudio y filtros explicados (2026-11-21, rama `feat/grafo-conceptos`)

- **Niveles de jerarquía** (`services/graph_map.hierarchy_levels`): nivel 0 = fundamentos; cada concepto está un nivel por debajo del más profundo de sus prerrequisitos (tolera ciclos). Nueva disposición «Por niveles» (por defecto): una franja por nivel con su cabecera, ordenada por asignatura y por el baricentro de los vecinos; «Libre» conserva la de fuerzas.
- **Estado de estudio** por concepto (`study`, a partir de la pregunta activa y `question_states`): desbloqueado, aprendiendo (contestado y nunca acertado), listo para estrenar, bloqueado por un prerrequisito (misma regla que `planning.blocked_new`) o sin pregunta activa, con repasos, fallos, última respuesta y fechas.
- Filtros: «Qué has estudiado» (también repasados y última respuesta fallada), rango de niveles, «Atenuar en vez de ocultar», cadena completa de prerrequisitos y dependientes al seleccionar. Color por estado de estudio o por nivel. Recorrido con el teclado (↑ prerrequisito, ↓ dependiente, ←/→ mismo nivel).
- **Claridad**: panel lateral con pestañas Concepto / Filtros / Lista; cada filtro lleva su explicación, la leyenda indica el modo de color y una línea de estado resume los filtros activos y cuántos conceptos se ven. Botón «Restablecer». Por defecto se muestra una asignatura y se ocultan los conceptos sin enlaces.
- **Caché**: el CSS y el JS propios se sirven con `?v=<huella>` (`labels.ASSET_VERSION`); tras actualizar el Core el navegador usaba el JS anterior con el HTML nuevo, y los filtros nuevos no hacían nada.

## Selección `weighted-finish-v4`: no repetir lo respondido hace menos de 24 h (2026-11-21, rama `feat/grafo-conceptos`)

- **Problema**: al contestar 20 preguntas y pedir otras 20 una hora después se repetían preguntas. Un acierto ya se programa a ≥ 1 día, pero un fallo vence a los 10 minutos (`AGAIN_DELAY`) y la fase de repasos va entera antes que la de nuevas, de modo que lo fallado volvía antes que cualquier pregunta nueva (no por recuerdo bajo: repasada hace una hora tiene recuerdo ~0,98). Eso es repetición, no repetición espaciada.
- **Cambio** (solo la selección; FSRS, historial y feed no cambian): tercera fase de *enfriadas*. Una pregunta no nueva con `last_review` de hace menos de 24 h (`COOLDOWN`, ventana deslizante) no compite con los repasos ni con las nuevas y solo rellena el presupuesto que quede, de la repasada hace más tiempo a la más reciente dentro de cada grupo; no gasta el cupo de nuevas. Si no hay nada más, sale: se reordena la cola, no se excluye. Los padres vencidos por propagación del fallo también se enfrían. `AGAIN_DELAY` se mantiene en 10 minutos para que una fallida siga siendo elegible como relleno.
- Core (`planning.is_cooled`, `select_candidates(..., now)`) y app (`Planning.isCooled`, `Planning.select(..., now)`) con vectores portables nuevos (`selection_cases` con `now_unix` y `last_review_unix`). `SELECTION_VERSION` pasa a `weighted-finish-v4` por defecto; v1–v3 siguen disponibles. Un APK anterior rechaza v4: **instalar primero el APK y después el Core**.
- Pruebas: `tests/test_cooldown.py`, vectores en `test_daily_plan.py`, `DomainTest` y `RepositoryTest`.

## Mapa visual del grafo (2026-11-20, rama `feat/grafo-conceptos`)

- **`/ui/graph/map`** (entrada «Mapa del grafo» del menú): lienzo con disposición por fuerzas (sin dependencias ni CDN; `ui/static/graph_map.js`). Cada punto es un concepto y cada línea un prerrequisito; relleno = tiene pregunta activa, anillo = no la tiene, trazo discontinuo = sin definir. Zoom con la rueda, arrastrar el fondo o los nodos, búsqueda por nombre o texto, filtro por asignatura, color por asignatura / tipo / estado de la pregunta y etiquetas según el zoom.
- Al hacer clic en un concepto el panel lateral muestra su texto completo (`claim`), etiquetas, de qué depende, qué depende de él y el enlace a su pregunta; la lista lateral permite leer todos los conceptos sin usar el lienzo.
- **`/ui/graph/map.json`** (`services/graph_map.py`): solo lectura, estados `active`, `stub` y `candidate`; las aristas `requires` van del prerrequisito al concepto que lo necesita. Pruebas en `tests/test_graph_map.py`.

## Ahorro de cuota de Codex: directorio fijo, caché del prompt y `gpt-6-luna` en generación (2026-11-20, rama `feat/grafo-conceptos`)

- **Hallazgo**: el 55 % del gasto del grafo es verificación y cada llamada pesa ~13k tokens, casi todos prefijo fijo de Codex. El backend creaba un directorio temporal distinto por llamada, así que la caché del prompt nunca acertaba (`cached_input_tokens` = 0).
- **`CodexCLIBackend`**: trabaja en un directorio fijo (`~/.cache/flashback/codex-cwd`; `workdir: random` para el comportamiento anterior). `ChatResult` incorpora `tokens_cached` y `tokens_reasoning`. Pendiente: guardarlos en `generation_runs` (hoy el Core solo guarda `tokens_in/out` y sobrestima el gasto).
- **Perfil `generate` con `gpt-6-luna` medium** (config local; `verify` sigue en `gpt-6.1-terra` xhigh, fijo). A/B con juez terra xhigh: `node_question` 83 % `ok` (luna-medium) frente a 69 % (terra-medium), diferencia no significativa; `extract_nodes` 98 % en ambos, aunque luna extrae algo menos de nodos. Sin probar: `fix_question`, `adopt_stub`, `link_parents` (todas se verifican después).
- **`usage_limit_wait`**: al agotarse la cuota el Worker espera hasta la hora indicada por Codex (pausa por perfil) y reanuda solo.
- **`flashback-core doctor`**: arreglo del error HTTP al consultar el Core (`cli.py`) y prueba en `test_pending_embeddings.py`.
- Benchmark (fuera del repo): `flashback-benchmark/`.

## Preparación del despliegue del grafo: embeddings como servicio y vectorización por lotes (2026-11-16, rama `feat/grafo-conceptos`)

- **Hallazgo**: en las dos pruebas del Capítulo 3 los 518 fragmentos no tenían vector. Tras `reindex-embeddings` los fragmentos solo se vectorizaban al reingerir el documento, en una única petición con
  todos sus fragmentos; con `google/embeddinggemma-2` en CPU (~2 fragmentos/s; 96 fragmentos tardan ~50 s) eso supera `EMBEDDING_TIMEOUT_S` (30 s), el cliente devuelve «sin vector» y quedan pendientes para
  siempre. Consecuencia: `link_parents` recuperó los chunks candidatos solo con BM25 y encabezado, no con la recuperación híbrida de la que se midió el 69 %. Los nodos sí tenían vector (se vectorizan en
  lotes pequeños en el pipeline).
- **`pending_embeddings.retry_chunks`** y **`flashback-core reindex-embeddings --embed`**: vectorizan los fragmentos vigentes en peticiones de `EMBEDDING_BATCH` (8) y las preguntas pendientes, con una escritura corta por lote
  y avisando si el servicio no responde. No cambia la ingesta ni el reintento de preguntas existentes.
- **`graph reset-questions --course <slug>`**: borra solo las preguntas (con su estado, historial, marcas y vectores) de una asignatura; sin la opción sigue borrando las de todas. En la BD real de Flashback el borrado global eliminaría
  728 preguntas activas de 4 asignaturas y 208 repasos, de los que `ia` solo aporta 102 y 81.
- **`deploy/systemd/flashback-embeddings.service`**: plantilla de la unidad de usuario del servidor de embeddings (CPU, `127.0.0.1:11435`, `HF_HUB_OFFLINE=1`).

## Grafo G9: salud del grafo, UI, CLI y cierre de la documentación (2026-11-16, rama `feat/grafo-conceptos`)

Cierra el plan de `GRAFO.md` (G2–G9). Código y pruebas de la etapa anterior sin cambios de comportamiento; esta añade medición y documentación.

- **`services/graph_health.py`** (`graph_stats`, sustituye al antiguo de `nodes.py`): solo SQL más un recorrido en memoria para la profundidad. Nodos por estado y stubs
  pendientes por situación de su adopción; procedencia y proporción de «estate atento»; veredictos del juez; descartes por motivo; forma (hojas, nodos con hijos, concentradores de 4 o más
  dependientes, profundidad media y máxima, nodos por fragmento, raíces con y sin `subjects` y cuántas no son definiciones); tipos semánticos y proporción de `fact`;
  una o varias fuentes; aristas y cuántas decidió `link_parents`; preguntas (por estado, nodos sin pregunta activa y con la retirada, **atascadas**, nuevas y **bloqueadas**,
  desbloqueadas, con prerrequisitos y con etiqueta); trabajos abiertos o fallidos y tokens por tipo de trabajo y por fuente. El coste y los trabajos abiertos cuentan desde el primer nodo
  (un `fix_question` fallido anterior al grafo no avisa).
- **CLI** `flashback-core graph stats` (JSON), **`GET /admin/graph`** (rol `admin`) y **página `/ui/graph`** de solo lectura con avisos (preguntas atascadas, trabajos fallidos, conceptos sin
  padre que no son definiciones, definiciones pendientes). Entrada «Grafo» en la navegación y en el glosario de la ayuda.
- **Etiquetas de la UI** para los trabajos del grafo (`extract_nodes`, `judge_nodes`, `verify_nodes`, `adopt_stub`, `link_parents`, `node_question`), que la cola mostraba sin traducir.
- **`verification.waiting_questions`**: la selección de preguntas atascadas, ahora compartida por la red de seguridad (`flush_waiting_questions`) y por la métrica.
- **Documentación**: `docs/GRAFO.md` pasa de plan a documentación de estado (modelo, pipeline, prompts, bloqueo y selección v3, operación, ajustes, límites conocidos); `docs/VERIFY.md` recoge los
  contratos de los trabajos que verifican o corrigen y la salud del grafo; `docs/UI.md`, `docs/INSTALL.md` (orden de despliegue y migraciones) y `CLAUDE.md`.
- Con los datos del Capítulo 3 (copia de la BD): 43 nodos, 42 preguntas con 26 bloqueadas al empezar, 4 raíces que no son definiciones, 83 llamadas y 1 219 300 tokens de entrada, las mismas cifras que el informe de esa prueba.

## Grafo G8: app Android con `weighted-finish-v3`, desbloqueo local y etiqueta «estate atento» (2026-11-16, rama `feat/grafo-conceptos`)

**Orden de despliegue:** instalar primero este APK y después actualizar el Core a G7 (`selection_version` por defecto `weighted-finish-v3`); un APK
anterior rechaza v3 con `ProtocolException` y conserva su réplica y sus respuestas.

- **Protocolo**: `Question.prerequisite_question_ids` y `attention`, `QuestionState.unlocked_at` y `last_correct`, todos con valor por defecto (una réplica
  guardada antes de G8 sigue decodificando). `validate()` rechaza una etiqueta desconocida, un id repetido, uno que no sea UUID y una pregunta que dependa
  de sí misma. `Parameters.validate` acepta `weighted-finish-v3`.
- **Room 3 → 4** (`MIGRATION_3_4`): tabla `provisional_progress(question_id, unlocked_at, last_correct, last_answer_at, applied_through_log_id)`. Es el estado
  provisional del desbloqueo, independiente del FSRS provisional: funciona aunque `offline_rescheduling` sea falso. Se escribe en `Repository.answer` y se
  borra cuando el Core confirma la respuesta (`SyncCoordinator.reconcile`) o al cambiar de Core.
- **Selección v3** (`Planning.blockedNew`, `Planning.failureDue`, `Repository.planInTransaction`): mismas reglas y mismos vectores portables que el Core
  (`gate_cases` de `planning_v1.json`). Se calculan sobre todas las preguntas del catálogo, no solo las de las asignaturas elegidas. El estado efectivo de una
  pregunta (`effectiveQuestion`) es el del Core con lo contestado sin sincronizar encima: el desbloqueo es el mínimo de ambos (monótono) y el último
  resultado y repaso son los locales si son posteriores. El desbloqueo local es inmediato en la **siguiente planificación** (una sesión ya creada no cambia sus
  preguntas); sin conexión, un acierto en el padre habilita a los hijos al crear la siguiente sesión.
- **Etiqueta «estate atento»** en la pantalla de estudio cuando `attention` no es nulo (`Planning.attentionText`).
- **Tests**: 53 unitarios en verde (los nuevos: vectores de bloqueo y propagación, campos opcionales y su validación, v3 aceptada, `effectiveQuestion`, y en
  `RepositoryTest` el desbloqueo sin conexión, un fallo que no desbloquea, la monotonía, el prerrequisito ausente, la propagación del fallo y que v2 ignore el
  grafo), `MigrationTest` 1→4, `lintDebug`, `assembleDebug`, `assembleDebugAndroidTest` y `RealCoreTest` contra el Core de este repositorio. **No se han
  ejecutado** los tests instrumentados (`connectedDebugAndroidTest`): no hay dispositivo.

## Grafo G7: bloqueo por prerrequisitos y selección `weighted-finish-v3` en el Core (2026-11-16, rama `feat/grafo-conceptos`)

Plan en `GRAFO.md` §8. Core solamente; la app (G8) debe instalarse **antes** de actualizar el Core: un APK anterior rechaza `weighted-finish-v3`
con `ProtocolException`. Cambiar `selection_version` cambia la huella de parámetros y los móviles hacen un bootstrap nuevo.

- **Migración `0010`**: `questions.prerequisites` (JSON) y `questions.attention`; rellena `question_states.unlocked_at` y `last_correct` desde
  `review_logs`; instala `sync_schema_v2` (los triggers de `questions` y `question_states` publican los campos nuevos; v1 sigue congelado) y
  vuelve a capturar las preguntas en el feed.
- **Desbloqueo desde el historial** (`replay.apply_progress`, usado por reseñas, `repair_question_states` y el CLI): `unlocked_at` es el primer acierto
  por fecha de respuesta (monótono; una respuesta antigua que llega tarde lo adelanta) y `last_correct` el resultado de la última.
- **Prerrequisitos efectivos** (`services/prerequisites.py`): aplana los padres sin pregunta activa (transparencia, §8.2) y deriva `attention` del nodo
  (`inferred`/`external`/`conflict`). Se recalcula solo antes de cada commit que toque nodos, aristas o preguntas de nodo (gancho de sesión) y
  escribe únicamente lo que cambia, de modo que los triggers publican una revisión nueva de la pregunta afectada. `graph refresh` lo fuerza.
- **Feed**: `QuestionDTO.prerequisite_question_ids` y `attention`; `StateDTO.unlocked_at` y `last_correct` (con valor por defecto: los snapshots
  anteriores siguen validando).
- **`weighted-finish-v3`** (ahora por defecto; v1 y v2 siguen disponibles): excluye las preguntas *nuevas* con algún prerrequisito sin acertar y hace
  elegible un padre inmediato cuyo hijo falló si el padre no se repasó después (sin tocar FSRS ni ordenar por impacto). El bloqueo y la
  propagación son funciones puras (`planning.blocked_new`, `planning.failure_due`) con vectores portables en `planning_v1.json` (`gate_cases`) que
  la app reproduce igual. Decisión de implementación: un prerrequisito que no está en las preguntas publicadas no bloquea; a igualdad de instante el
  padre cuenta como repasado.

## Grafo: plural en `entity_key`, adopción y re-verificación por lotes, preguntas que se quedaban sin verificar (2026-11-16, rama `feat/grafo-conceptos`)

Ajustes tras revisar el Capítulo 3 de `ia`. Sin reprocesar todavía; las pruebas no han lanzado trabajos al backend.

- **Singular/plural en `entity_key`** (determinista, sin tokens): «Sistema experto» = «Sistemas expertos», «Red neuronal» = «Redes neuronales»,
  «Índice» = «Índices», «Animal» = «Animais». Quita la «-s» y la «-e» final de cada palabra de 4 letras o más (también al singular, por eso
  «agente»/«agentes» coinciden), con excepciones para «-sis», «-us», días de la semana y las «-ces» de singular en «-z» (matriz). Las siglas y los
  símbolos (`DES`, `A*`, `C++`) no cambian. Afecta a toda resolución de nombres (sujetos, `requires`, stubs, alias, sección de adopción y nodos con
  el mismo nombre, que van siempre al juez). Es una clave en memoria: no hay migración. Límite conocido: «interfaces» no coincide con «interfaz».
  No se toca `NODE_JUDGE_THRESHOLD` ni se evitan los falsos prerrequisitos entre conceptos hermanos (decisión: se toleran).
- **Corrección de un fallo previo**: `same_name` del borrador compartía la lista con el índice de nombres y acababa conteniendo al propio
  nodo, que se juzgaba contra sí mismo cuando ya existía otro con su mismo nombre. Ahora se copia y `find_neighbors` excluye al propio nodo.
- **Un nodo ya no es sujeto de sí mismo** (hallado en la repetición del Capítulo 3): «Razonamiento hacia atrás» listó su propio nombre como
  `subject`; `EntityIndex.find(..., exclude=propio)` no lo encontraba y se creaba un stub homónimo, adoptado después como padre `inferred`
  con una arista hacia el propio nodo. Ahora el extractor descarta los sujetos con la misma `entity_key` que el nodo. Sin reprocesar todavía.
- **Adopción por lotes** (`GRAPH_ADOPT_BATCH`, 6): un `adopt_stub` por documento y lote con `stubs[]` y salida `items[]` (`nodes.adopt@3`);
  antes uno por stub. La verificación de los padres adoptados va agrupada: los `inferred`/`external` en un único `verify_nodes` sin fragmento
  (su evidencia son los claims de sus hijos) y los `text` por su sección. Los trabajos `adopt_stub` con el formato antiguo ya no se aceptan.
- **Re-verificación agrupada tras corregir**: las correcciones (`fix_question`) siguen siendo un trabajo por pregunta, pero la última de las
  hermanas de una verificación encola un solo `verify_questions` con todas las corregidas. Antes cada corrección tenía su propia
  verificación: en el Capítulo 3, 41 trabajos `verify_questions` para 10 fragmentos (el 31 % de los tokens de entrada).
- **Corrección en lote** (`VERIFY_FIX_BATCH`, 6): las preguntas rechazadas por una misma verificación se corrigen en un solo `fix_question`
  (`questions[]` → `items[]`, `qg.fix@3`), cada una con su categoría y con la observación del verificador (`verifier_note`, su `journal_entry`:
  el verificador no da motivo por pregunta, solo categoría, así que la nota es la del lote entero). Las marcas del usuario (`origin: flag`) van
  en lotes de 1 con la misma forma. Un `fix_question` en formato antiguo ya no se acepta. `VERIFY_FIX_ROUNDS` sigue en 1 y RV-5 sigue exigiendo el porqué.
- **Explicaciones de comparativas y propiedades sin causa en el apunte**: `qg.node@4` (QN-6) y `qg.fix@3` indican usar conocimiento general
  del dominio, como ya permite QG-8, para explicar el mecanismo o la razón técnica, sin cambiar la respuesta ni contradecir el claim. En el
  Capítulo 3, 6 de las 10 preguntas retiradas lo fueron por `bad_explanation` (la explicación reformulaba la respuesta o su inversión) y
  las otras 4 por distractores poco plausibles o ambiguos.
- **`qv.verify@3`** (alineación con QG-8): RV-5 sigue exigiendo el porqué, pero la explicación puede apoyarse en conocimiento general correcto del
  dominio para explicar el mecanismo o la razón técnica, siempre que no contradiga el fragmento ni cambie la respuesta; que esa causa no figure en
  el fragmento ya no es motivo de rechazo (RV-1 y RV-2 se siguen juzgando solo con el fragmento). Motivo: en la repetición del Capítulo 3, «Certeza de
  las soluciones» se retiró con dos `bad_explanation` cuyo motivo era que la causa «no figura en el fragmento», justo lo que `qg.node@4` y `qg.fix@3`
  piden. Con `qv.verify@2`, 4 de las 5 comparativas de programación convencional frente a sistemas expertos habían pasado.
- **Preguntas atascadas en `pending_verification`** (no era un `fix_question` fallido: la pregunta nunca llegó a tener trabajo de
  verificación). Causa: el último `node_question` de un fragmento no llamaba a `flush_question_verification` si activaba todas sus preguntas
  (padre adoptivo), y las que habían dejado esperando los trabajos anteriores quedaban sin verificar. Ahora todo `node_question` hace el
  flush, y el flush no incluye preguntas que ya viajan en una verificación o están en corrección. Red de seguridad
  (`verification.flush_waiting_questions`): se ejecuta en `graph advance` y cuando un `node_question` o `fix_question` falla del todo o
  termina en conflicto; una corrección fallida retira su pregunta (como `unfixable`). Un trabajo que caduca por `max intentos agotados` en
  `claim` no pasa por ahí: lo recoge `graph advance`.

## Grafo de conocimiento G2–G6: nodos, juez, verificación, stubs y pregunta por nodo (2026-11-13, rama `feat/grafo-conceptos`)

Plan completo en `GRAFO.md` (fuera del repositorio). Implementado el núcleo de generación; **no** hay todavía bloqueo
por prerrequisitos ni cambios en la app (G7–G9 pendientes de revisar los resultados).

**Cambio posterior (claim más largo):** el `claim` pasa de «una o dos frases» a «hasta unas 5 líneas» (~500 caracteres,
sin fijar nº de frases). Prompts `nodes.extract@3` y `nodes.adopt@2`; límite del esquema 600 → 800 caracteres. Los nodos
generados con `extract@2` conservan claims cortos; hay que reprocesar para que el cambio surta efecto.
`qg.node@2` quita el tope de «unas 25 palabras» en la respuesta de la pregunta (QN-1): la longitud la marca el claim.
`nodes.verify@2`: el verificador juzga el claim contra el fragmento completo y no contra la cita (NV-1; con `@1` rechazaba como
`unsupported` claims que sí estaban en el fragmento, p. ej. «no respalda la afirmación, aunque esta aparezca en el fragmento»), la
notación matemática (LaTeX frente a glifos Unicode del PDF) no cuenta, y un claim con varias ideas relacionadas ya no se rechaza (NV-3;
la categoría `multiple_ideas` sigue en el esquema por compatibilidad). Con `@1`, 52 de 241 candidatos de `ia` salieron
`unsupported` y 18 `multiple_ideas`. Sin reprocesar todavía.

**Ajustes tras revisar la ejecución de `ia` (sin reprocesar todavía)**
- Juez: `NODE_JUDGE_THRESHOLD` 0,85 → 0,88 y `NODE_JUDGE_MAX_CANDIDATES` 3 → 6. Calibrado con los 473 pares juzgados: el 83 % salió
  `distinct` y la similitud no separa las clases (`same` desde 0,858, `distinct` hasta 0,934). Con 0,88 el juez recibe 170 pares (el 36 %),
  44 de 62 trabajos y conserva 17 de 20 `same`; los tres que se pierden son paráfrasis entre gallego y castellano. Los pares con el mismo
  nombre siguen yendo siempre al juez. Con 0,90 se perdería el 30 % de los `same` y el 70 % de las relaciones `detail_of`/`parent_of`.
- Resolución de nombres: `EntityIndex` solo contiene nodos `active` y `stub`. Antes incluía candidatos sin verificar y 31 aristas
  `requires` (y 16 sujetos) acabaron apuntando a padres rechazados, sin crear el stub que habría rellenado la adopción. Ahora el sujeto
  crea un stub, los verificados del mismo lote se enlazan entre sí y un nodo rechazado deja sin aristas ni sujetos resueltos.
- `node_question` agrupa los nodos de un fragmento (`NODE_QUESTION_BATCH`, 6): un trabajo por fragmento y lote, con `node_ids` y `questions[]`
  (`qg.node@3`). Cada llamada gastaba unos 12,7k tokens de entrada (sobrecarga fija del backend) aunque el nodo ocupe decenas. `graph advance`
  reencola los nodos activos sin pregunta. Los trabajos antiguos con `node_id` se siguen leyendo.
- Contexto contiguo: `extract_nodes` (`nodes.extract@4`) y `verify_nodes` reciben `background_before`/`background_after` (final del apartado
  anterior y principio del siguiente, mismo apartado, `GENERATION_NEIGHBOR_CHARS`), como ya hacía la generación de preguntas. Es contexto: los
  nodos y la cita salen solo del fragmento.
- Extracción que divide (`nodes.extract@4`, EN-3b): si un fragmento reúne ideas independientes (se pueden preguntar por separado), el extractor crea
  un nodo por idea, cada uno con su cita, y enlaza con `requires` las que dependen de otra; una definición con su utilidad o sus condiciones sigue
  siendo un nodo. Así el artefacto no omite parte del nodo y `multiple_ideas` deja de ser motivo de rechazo.
- **`link_parents`** (nuevo trabajo, `nodes.link@1`, `services/links.py` y `services/retrieval.py`): cuando ya no quedan trabajos de nodos en
  curso, cada nodo activo sin `requires` entrante que no sea `definition` recibe candidatos a padre por recuperación híbrida (vectores + BM25 +
  encabezado, fusión RRF): 5 nodos del curso y 5 chunks del documento (`LINK_CANDIDATES_*`). Un LLM decide por sección y lote
  (`LINK_PARENTS_BATCH`, 6): padre existente (`node_id`), padre nuevo (`new_name` + el chunk que lo define) o raíz. Un padre nuevo es un stub cuyo
  `section_chunk_id` es ese chunk, y la adopción actual lo rellena en modo `text` y lo verifica. Las aristas pasan por la comprobación de ciclos
  (`would_cycle` + `add_edge`); los descendientes del nodo nunca son candidatos. `GRAPH_LINK_PARENTS=false` lo desactiva; `graph advance` lo relanza.
  `graph extract --heading «Capítulo 3»` limita la extracción a los chunks cuyo encabezado lo contiene.
- Prueba de recuperación previa (`graph-run/retrieval_experiment.py`, 66 aristas `requires` de `ia` ocultadas una a una): el padre está entre los
  5 primeros nodos el 82 % de las veces (híbrido, consulta = el hijo) y su chunk definidor entre los 5 primeros el 69 % en las aristas con padre e hijo
  en chunks distintos (azar: 7 %). Sirve para generar candidatos, no para decidir.
- `graph-run/retrieval_experiment.py`: prueba de recuperación (vectores, BM25 y fusión) sobre las aristas `requires` existentes, para decidir el
  RAG de la adopción de stubs. Solo lectura y sin tokens de Codex.

**Hecho**
- Migración `0009`: `nodes`, `node_aliases`, `node_subjects`, `node_evidence`, `node_edges`, `node_tags`, `vec_nodes`;
  `questions.node_id` (índice único `(node_id, type)`: un artefacto por tipo y nodo) y `question_states.unlocked_at` /
  `last_correct` (columnas reservadas para G7).
- Tubería en `services/nodes.py`: `extract_nodes` → duplicado exacto y cita literal (sin LLM) → embeddings + `judge_nodes`
  solo por encima de `NODE_JUDGE_THRESHOLD` → `verify_nodes` → aristas, sujetos y stubs → `adopt_stub` (texto → inferido →
  externo) → `node_question` → `verify_questions` existente. Las preguntas de un mismo fragmento se verifican juntas.
- Worker: prompts `nodes.extract@2`, `nodes.judge@1`, `nodes.verify@1`, `nodes.adopt@1`, `qg.node@1` y sus handlers.
- CLI: `flashback-core graph extract|advance|stats|reset-questions`.
- Embeddings: modelo `google/embeddinggemma-2` (768 d) con prefijo de similitud simétrica y servidor local en
  `deploy/embedding-server/` (formato OpenAI). Las tablas `vec_*` se recrean con `flashback-core reindex-embeddings`.

**Decidido al implementar (diferencias con el plan)**
- Los nombres de entidad se resuelven por coincidencia exacta o alias tras normalizar (sin tildes, signos ni artículos).
  Con este modelo los embeddings de nombres cortos no discriminan (DES~RSA 0,86 frente a DES~Data Encryption Standard 0,87),
  así que no se usan para nombres; el embedding solo se aplica a claims.
- La similitud entre claims está comprimida (~0,80 de mediana entre pares no relacionados): el embedding solo filtra y decide el juez.
- Un padre adoptivo `inferred`/`external` activa su pregunta tras validarla mecánicamente, sin `verify_questions` contra el
  fragmento (que no lo define); queda con `provenance` distinta de `text`.

**Pendiente/límites**
- G7 (bloqueo y selección v3), G8 (app) y G9 (UI y métricas) no están hechos. El desbloqueo, `unlocked_at` y `last_correct`
  todavía no se calculan.
- Los nombres con variantes que no se normalizan igual («DES» / «Data Encryption Standard») crean stubs duplicados.
- `NODE_JUDGE_THRESHOLD` (0,85) y `node_max_per_chunk` (8) están sin calibrar con más de una asignatura.

**Dependencias nuevas:** solo para el servidor de embeddings (entorno aparte): `torch`, `torchvision`, `sentence-transformers`.

## Post-H8 — Selección diaria v2: nuevas mezcladas entre asignaturas (2026-11-13)

**Hecho**
- Causa: con `weighted-finish-v1` las nuevas se desempataban por `course_id`; con un solo grupo y sesiones cortas solo salían las asignaturas de id bajo (redes y SO I nunca llegaban).
- `weighted-finish-v2`: el desempate es el SHA-256 del UUID de la pregunta (sin `course_id`). Mantiene la regla de no repetir asignatura consecutiva. Core (`services/planning.py`) y móvil (`Planning.kt`) lo implementan igual; vectores portables en `planning_v1.json` (casos v1 y v2 + caso de mezcla).
- Nuevo ajuste `SELECTION_VERSION` (`weighted-finish-v2` por defecto, `weighted-finish-v1` para volver atrás). Cambiarlo cambia la huella de parámetros: los móviles hacen bootstrap solos, sin reinstalar. El móvil acepta ambas versiones y muestra la activa en Ajustes.

**Pendiente/límites**
- Un APK anterior rechaza `weighted-finish-v2` (`ProtocolException`): instalar primero el APK nuevo y después actualizar el Core.

**Dependencias nuevas:** ninguna.

## Post-H8 — Generaciones desbocadas: causa y guarda (2026-11-11)

**Hecho**
- Causa localizada: el modelo cierra bien el JSON hasta cierto punto y luego emite espacios y tabuladores sin fin; ~15 % de las generaciones, independiente del prompt, el tamaño o las plazas. Cada una bloqueaba una plaza hasta el límite de tiempo (≈40 % del tiempo de plaza en la tanda de redes).
- `codex_cli`: guarda `StreamWatch` (aborta al detectar `runaway_whitespace` blancos seguidos y repite en el mismo trabajo, `runaway_retries`), diagnósticos con la última salida, lector propio del registro. `timeout_s` de `generate` a 40 s en la configuración de usuario.
- Subir un apunte desde la web ya no genera solo: `GENERATION_REQUIRE_CONFIRMATION='true'` en `core.env`; la generación se lanza desde «Generación». Test nuevo.

**Pendiente/límites**
- La guarda se probó con un Codex falso y 20 llamadas reales sin desbordes (no se pudo provocar uno a voluntad); queda medir la tasa real en la próxima tanda.
- Solo con `transport: http`.

**Dependencias nuevas:** ninguna.

## Post-H8 — Explicaciones didácticas y marca «Mejorar explicación» (2026-11-11)

**Hecho**
- Las explicaciones repetían la respuesta (media 124 caracteres, mínimo 60). Prompts de generación, corrección y verificación v2: 2-4 frases (250-450 caracteres) con idea clave, causa y contraste con el distractor más tentador; se permite conocimiento general solo para explicar. El verificador marca `bad_explanation` si la explicación solo reformula. Core: V3 exige 150-600 caracteres y V7 que aporte al menos 6 palabras significativas más que el enunciado y la respuesta.
- Trabajo `improve_explanation` (perfil `generate`, uno por pregunta; sin perfil nuevo): solo cambia la explicación, sube `payload_version` y llega al móvil por la réplica.
- Marca con tipo (`question_flags.kind`, migración 0008; `POST /flags` con `kind` = `wrong`|`explanation`): «Mejorar explicación» no oculta la pregunta ni pasa por el revisor y encola un `improve_explanation` de prioridad manual. En la app, «Marcar para revisión» abre un diálogo con las dos opciones (Room v3, `MIGRATION_2_3`).
- Se encolaron a mano 397 trabajos `improve_explanation` (prioridad masiva) para las preguntas existentes; la cola sigue pausada y el Worker parado por decisión del usuario.
- Verificado con Codex real: 2 preguntas generadas con el prompt nuevo (247 y 254 caracteres, validan), un `improve_explanation` de extremo a extremo desde la app en un emulador contra una copia del Core, y una explicación tautológica marcada `bad_explanation`.

**Pendiente/límites**
- 66 de las 397 explicaciones ya cumplen las reglas nuevas; se reescriben igualmente porque se pidieron todas.
- CI de Android: la causa del fallo (`setup-android@v3` ejecutando `sdkmanager tools`) está corregida en el workflow pero aún sin comprobar en GitHub.

**Dependencias nuevas:** ninguna.

## Post-H8 — Paralelismo en el Worker y `avoid` al reclamar (2026-11-11)

**Hecho**
- Worker: `concurrency` por perfil (1-16) con un hilo por plaza; la pausa por cuota agotada es por perfil (`paused_until`) y el bucle de cada plaza registra y reintenta los fallos inesperados en lugar de morir. El Core acumula los perfiles de las reclamaciones de un mismo `worker_id` para que Ajustes muestre todos.
- Core: `generate_questions` recalcula `avoid` al reclamarse (`refresh_avoid`): preguntas del propio fragmento primero, después las más recientes del documento, activas y pendientes de verificar, y las similares por vector si existen. Lo guardado al crear el trabajo no cambia.
- Configuración de usuario: `generate` y `verify` con `concurrency: 3`, `build` en 1.

**Pendiente/límites**
- Sin embeddings activos solo se detectan duplicados idénticos; el servicio de embeddings es externo y no está configurado (ninguna pregunta ni fragmento tiene vector).
- El paralelismo gasta la cuota de Codex más deprisa; no hay límite de ritmo configurable.

**Dependencias nuevas:** ninguna.

## Post-H8 — El Worker espera cuando se agota la cuota de Codex (2026-11-10)

**Hecho**
- Con la suscripción de ChatGPT agotada («You've hit your usage limit… try again at 11:19 PM»), `codex exec` terminaba con código 1 y el Worker marcaba como fallido cada trabajo que reclamaba: 329 en pocos minutos. Ahora el backend lee los eventos `error`/`turn.failed` de Codex; si es un límite de uso lanza `BackendUnavailable`, el Worker devuelve el trabajo a la cola sin gastar intentos y espera hasta la hora indicada (o 10 min si no hay hora; máx. 12 h). Los demás errores incluyen el mensaje de Codex en el fallo del trabajo.
- Los 329 trabajos fallidos por esta causa se reencolaron con el reintento de la cola.

**Pendiente/límites**
- La espera es del Worker entero (todos los perfiles comparten backend); si solo un perfil estuviera limitado, también esperarían los demás.

**Dependencias nuevas:** ninguna.

## Post-H8 — Nuevo diseño de la interfaz del Core y de la app (2026-11-10)

**Hecho**
- Core web: diseño de los prototipos (`flashback-prototipos`): tema oscuro, Baskervville en títulos y cifras, IBM Plex Sans/Mono (fuentes y licencias OFL en `ui/static/fonts`), carril lateral con grupos Espacio / Trabajo de la IA / Sistema, cabecera con migas y estado del Worker, Inicio con portada e indicadores, tarjetas de asignatura. Se conservan los nombres de clase existentes, así que todas las pantallas adoptan el estilo. En móvil el carril se sustituye por un selector.
- App Android: tema Compose con la misma paleta (variante clara incluida), tipografías como recursos, iconos de los prototipos, barra de navegación inferior, portada con la bombilla rota (vector), icono de la app nuevo, pantallas de Inicio, Repasar, Estudio (opciones A-D), Resultados, Asignaturas, Sincronizar, Ajustes y Conexión. Los textos que usan los tests instrumentados se conservan. El aviso de estado se cierra solo a los 6 s.
- Verificado en el emulador Pixel 7 (API 35) contra una copia del Core.

**Pendiente/límites**
- Los prototipos incluyen simulaciones (cola, conexión) que no se han portado; solo se implementó la interfaz.
- Los tests instrumentados de la app no se han podido ejecutar en este entorno.

**Dependencias nuevas:** ninguna (tres fuentes OFL como recursos).

## Post-H8 — Eliminar una asignatura con todo su contenido (2026-11-10)

**Hecho**
- `services/course_purge.py` y botón en la página de cada asignatura: borra documentos, preguntas, repasos, trabajos, ejecuciones, verificaciones y diario. Antes toma una copia de la base; la carpeta se archiva en `archive/courses/` y los repasos se retiran del diario `reviews.jsonl` (se guardan en `reviews-removed.jsonl`), porque `restore` falla al reaplicar repasos de preguntas inexistentes. Los triggers de réplica generan las bajas para el móvil.
- Se usó para eliminar `computacion-grafica` (1 documento, 208 preguntas, 16 repasos).

**Pendiente/límites**
- No hay deshacer en pantalla: recuperar una asignatura exige restaurar la copia de la base y devolver la carpeta archivada.

**Dependencias nuevas:** ninguna.

## Post-H8 — Sin límite diario por defecto y Inicio de la app más claro (2026-11-10)

**Hecho**
- `NEW_QUESTIONS_PER_DAY` y `DAILY_QUESTION_BUDGET` valen 10000 (máximo admitido) por defecto: no hay cupo diario y una sesión solo se acota por el tamaño que elige el usuario. Los cupos (20 nuevas y 50 respuestas al día) eran un valor por defecto copiado de Anki que no se había pedido; siguen disponibles como ajuste opcional. FSRS no los necesita. El contrato móvil no cambia (mismos campos, otros valores).
- App: Inicio y Preparar repaso explican qué toca repasar ahora, cuánto se ha respondido hoy y el total del catálogo (total, estrenadas, sin estrenar); los textos de cupo solo aparecen si hay un cupo activo. El botón «Todas dentro del presupuesto» pasa a «Todas las disponibles (hasta 500)».

**Pendiente/límites**
- `DAILY_REVIEW_GOAL` (20) sigue existiendo como meta para la racha; no limita nada.
- Los fallos se vuelven a presentar el mismo día por el planificador FSRS; los aciertos vuelven más tarde.

**Dependencias nuevas:** ninguna.

## Post-H8 — Codex: generaciones desbocadas y diagnóstico (2026-11-09)

**Hecho**
- Worker `codex_cli`: conserva el `stderr` de Codex y lo resume (eventos recibidos y últimas líneas) en el error de los trabajos que agotan el tiempo o fallan; nuevas opciones `transport` (`default`|`http`) y `stream_idle_timeout_s`.
- Causa de los «cuelgues» observados con 196 trabajos en cola: la generación se desboca (el modelo no cierra la respuesta); ver `docs/LLM.md`. Mitigación en la configuración del usuario: `timeout_s: 75` en `generate`, 180 s en el resto, `transport: http`.

- UI: «Últimos trabajos» ordenaba por número de trabajo y no por hora de fin, así que los resúmenes de diario (ids altos) tapaban todo lo demás; ahora ordena por `updated_at`.
- Diario: `journal_compact` ya no se lanza al superar un tamaño sino **al terminar la actividad de la asignatura** (su último trabajo pendiente: subir un archivo, generar, verificar y corregir son una tanda). Una compactación nunca encadena otra. Solo si las entradas sin compactar superan `JOURNAL_FORCE_TOKENS` (12000 por defecto) se compacta antes, para acotar el trabajo. `JOURNAL_MAX_TOKENS` pasa a ser el límite del diario ya compactado y la plantilla `journal.compact` (v2) pide la mitad. Antes se lanzaba cada 4-5 entradas (14 veces en una hora), con prioridad de generación.

**Pendiente/límites**
- No se conoce qué texto emite el modelo al desbocarse. Sin `maxLength` en el esquema de salida no hay cota de longitud por campo; se probó descartar cuelgues de red/websocket pero no se ha comprobado si añadir `maxLength` (o `maxItems` ya presente) es admitido por el modo estricto de Codex.
- Los trabajos `generate_questions` que fallan con `V3: explicación demasiado corta` reintentan sin pasar la causa al modelo (ya listado arriba).

**Dependencias nuevas:** ninguna.

## Post-H8 — Pruebas reales: Codex en todos los perfiles y revisión de usabilidad (2026-11-06)

**Hecho**
- Worker: `codex_cli` admitido en `generate` y `build` con `allow_external: true`; parámetros `effort` y `executable`; script `deploy/switch-worker-profile.sh` y `worker-profiles.codex.example.yaml`. Pruebas del Worker: 37.
- Interfaz web rehecha en lenguaje llano: Inicio con avisos y siguiente paso por asignatura, página de Ayuda con glosario, menú «Trabajo de la IA», indicador de estado en la cabecera, cola con acción principal «Dejar trabajar a la IA», informe de lint agrupado con acciones, pregunta en formato de test, CSS legible y responsive.
- Datos de prueba reiniciados (copia previa hecha): preguntas, trabajos, ejecuciones y diario de generación.
- Piloto con Codex (`gpt-6.1-terra`, 3 fragmentos): generar → verificar → corregir → re-verificar → 7 preguntas activas en ~1 min.

**Pendiente/límites**
- Hallazgos del modelo local sin resolver: `length_bias` no detecta que la respuesta sea la más larga; el reintento por frase prohibida (V5) repite el prompt sin feedback; la verificación (prioridad 5) espera a toda la generación manual (10); cada intento inválido se registra dos veces en `generation_runs`.
- Con Codex el mismo modelo genera y verifica.

**Decisiones tomadas (Propuesto → a confirmar)**
- `allow_external` como confirmación explícita para sacar contenido de los apuntes del equipo en `generate`/`build`.

**Dependencias nuevas:** ninguna.

## H8 — Despliegue, operación y copias (2026-11-06)

**Hecho**
- Copias (N28, `services/backup.py`, tabla `backup_runs`, migración `0007`): volcado JSONL de preguntas en cada alta o cambio (con `format_version`, limitado por `BACKUP_QUESTIONS_MIN_INTERVAL_S`, rotación `BACKUP_QUESTIONS_KEEP`), `reviews.jsonl` de solo añadir e idempotente por id, y copia coherente de la base de datos con la API de backup de SQLite (spike S3: escrituras concurrentes) comprobada al arrancar y en cada petición, en un hilo en segundo plano, cada `BACKUP_DB_INTERVAL_H` (72 h).
- CLI `flashback-core`: `doctor`, `migrate`, `backup`, `restore` (restaura la BD, reaplica los repasos que falten desde `reviews.jsonl` y recalcula el estado FSRS por replay), `reindex-embeddings` (pendiente desde H1) y `devices add|list`.
- Pantalla de Ajustes (nº 11): configuración efectiva en solo lectura, dispositivos con token enmascarado, versiones, estado de las copias y **aviso si la última copia es más antigua que `BACKUP_STALE_WARN_H`**, con botón «Copia ahora».
- `deploy/install.sh` (Debian 13 y Linux Mint 22; idempotente, tokens mostrados una vez, archivos de configuración con permisos 600), unidades systemd de usuario (Core con reinicio; Worker sin habilitar, porque la GPU solo se usa cuando el usuario lo decide), `deploy/docker/` (Core opcional), perfiles de ejemplo del Worker, y los documentos `docs/INSTALL.md`, `docs/NETWORK.md` (Tailscale), `docs/BACKUP.md` y `docs/SPIKE-S3.md`.
- Pruebas: Core 379, Worker 33.

**Aceptación (2026-11-06)**
- Instalación desde cero en un contenedor `debian:13` limpio (Python 3.13.5) con `deploy/install.sh --yes --no-systemd --with-worker`: crea el entorno, migra 0001→0007, crea los tokens y `doctor` sale sin errores (solo avisos esperados: sin copias aún y sin servidor de embeddings).
- Restauración: con el Core en marcha se registró un repaso, se hizo una copia, se registró otro repaso posterior, se **destruyó la base de datos** y se restauró: `integrity_check` correcto, los dos repasos presentes (el posterior a la copia se recuperó desde `reviews.jsonl`) y el estado de cada pregunta intacto; `doctor` volvió a salir en verde y el aviso de copias se limpió.

**Pendiente / límites**
- No se probó con systemd real (la prueba usó `--no-systemd`; las unidades se validaron con `systemd-analyze verify`), ni en Mint 22, ni con la imagen Docker del Core, ni con `shellcheck` (no instalado).
- La marca de volcado de preguntas pendiente vive en memoria: un cierre brusco puede perder el último volcado agrupado (los datos siguen en SQLite). Si falla la escritura de `reviews.jsonl` se registra el error y no se reintenta automáticamente. El cerrojo de copias protege los hilos de un proceso, no varias instancias del Core.
- El alta de dispositivos desde la UI (opcional) no se hizo: se hace con `flashback-core devices add`.
- `docs/SPIKE-S3.md` y `docs/BACKUP.md` son breves.
- Las copias se guardan en el mismo `DATA_DIR`: protegen frente a corrupción, no frente a la pérdida del disco; falta la copia fuera del equipo.

**Decisiones tomadas (Propuesto → a confirmar)**
- Volcado de preguntas con límite de ritmo (60 s) en lugar de un volumen por cada cambio individual.
- El instalador reutiliza los dispositivos existentes de `devices.conf` en vez de regenerar tokens.

**Dependencias nuevas:** ninguna.

## H7 — Marcas, Codex y estadísticas (2026-11-06)

**Hecho**
- Core: `verify_flagged` (perfil verify). Cinco marcas pendientes (`FLAG_BATCH_SIZE`) crean un lote; `force_flag_batch` y `POST /admin/flags/review-now` lo fuerzan con menos. Una marca injustificada devuelve la pregunta a `active` sin cambios y con su estado FSRS intacto (`flag_rejections` +1); una segunda marca tras un rechazo la retira. Una justificada pasa por `fix_question` y nueva verificación: si la respuesta correcta no cambia, vuelve `active` con `payload_version` +1 y conserva FSRS; si cambia, nace una pregunta nueva (`replaces_id`, FSRS desde cero) y la antigua queda `retired`; sin arreglo, `retired`. Resultados duplicados o tardíos son idempotentes; todo queda en `verifications`.
- Métricas (`services/quality.py`, endpoints `/admin/quality`, `/admin/flags`, `/admin/stats/*`) y contrato en `docs/VERIFY.md`.
- Worker: manejador `verify_flagged` (`qv.flagged@1`, contexto limpio) y backend **`codex_cli` real** (`codex exec`, sandbox de solo lectura, esquema de salida, timeout, cancelación, aviso de que los fragmentos viajan a un servicio externo; solo para el perfil `verify`).
- UI: pantallas 8 (Verificación: marcas, retiradas, calidad por modelo/plantilla/versión, backend del revisor) y 10 (cobertura y estadísticas).
- Spike S4 (`docs/SPIKE-S4.md`): invocación comprobada contra `codex-cli 0.166.0`.
- Pruebas: Core 373, Worker 33.

**Aceptación real (2026-11-06)**: Core + Worker con `verify` = Codex (`gpt-6.1-terra`) y `generate` = modelo local. Cinco preguntas sobre un fragmento de grafos (cuatro correctas, una deliberadamente falsa «BFS usa una pila»), las cinco marcadas ⇒ **un único lote**; Codex lo resolvió en **17 s** y rechazó correctamente las 4 marcas injustificadas (vuelven `active` sin cambios, `flag_rejections=1`) y aceptó la justificada (`wrong_answer`). El corrector local la declaró no arreglable (el fragmento no da para cinco distractores plausibles) ⇒ `retired`, que es el desenlace previsto por el plan. El camino «corregida y re-verificada ⇒ active con `payload_version` 2» está cubierto por pruebas con salidas simuladas, **no** se observó con el modelo real.
- Una ejecución real (lote sintético de 2 preguntas) midió 14 889 tokens de entrada y 68 de salida: casi todo es contexto fijo del propio CLI.

**Defecto encontrado en la aceptación y corregido:** el Core no envía `journal` en `verify_flagged` (el lote mezcla asignaturas) y el manejador del Worker lo exigía ⇒ el trabajo fallaba 3 veces con `'journal'`. Las dos piezas se escribieron en paralelo con supuestos distintos y las pruebas simuladas no lo vieron. El Worker ya tolera su ausencia (con prueba).

**Pendiente / límites**
- Solo 1 lote real de S4 con datos sintéticos (el plan pide 3, incluidas secciones de apuntes) y sin comparar con un modelo más económico; falta medir el coste real en la cuenta del usuario.
- La pantalla de Verificación muestra el backend de la **última ejecución** del revisor; el Core no conoce la configuración actual del Worker.
- Las marcas sobre preguntas sin fragmento vigente quedan pendientes (no pueden dar contexto al revisor).

**Decisiones tomadas (Propuesto → a confirmar)**
- La pregunta marcada permanece `flagged` (oculta) mientras el lote y la corrección están en curso.
- El modo de compuerta «vaciar» pasa a `paused` cuando la cola queda vacía, también tras un fallo (hay que volver a abrirla para reintentar).

**Dependencias nuevas:** ninguna (Codex es una herramienta externa, N29).

## H6 — Constructor de apuntes (2026-11-05)

**Hecho**
- Core: `note_builds`, `note_build_sources`, `build_section_units` y `jobs.build_id/step/step_key` con índice único parcial (migración `0006`); orquestador en `services/builds.py` con encadenado dentro de la transacción de `result` (sin bucle de fondo): modos **identidad** (sin LLM), **síntesis** (inventario → esquema → referencias → redacción por tema con texto íntegro → lint → `verify_notes` → `build_fix` → cierre) e **integración** (`build_integrate`: modifica el mismo Apunte, solo reescribe las secciones afectadas; una Fuente de referencia posterior solo amplía). Verificación del plan por identidad (faltantes ⇒ repregunta ⇒ «Material sin clasificar»; ids inventados rechazados), aprobación opcional del esquema, cancelación y reintento de paso, informe, procedencia y encolado de la generación al cerrar (D9, con prioridad masiva).
- API `POST/GET /courses/{slug}/builds`, `GET /builds/{id}`, `cancel`, `retry-step`, `approve`, `PUT outline` (C6) y contrato completo en `docs/BUILDER.md`.
- Worker: manejadores y plantillas versionadas `build.inventory|outline|refs|section|integrate|fix|verify@1` con las reglas SY-1..8 y ST-1..8.
- UI: pantalla «Constructor» (lista, nuevo build con modo propuesto, seguimiento por pasos con refresco, edición y aprobación del esquema, cancelar, reintentar, informe, «Mejorar con IA»).
- Pruebas: Core 361, Worker 17 (con backend simulado), y aceptación real con el modelo local (abajo).

**Aceptación con el modelo local (qwen3.6-35b-a3b, RTX 3060), 2026-11-05**
Material: 5 recortes de `fixtures/demo-ia` (≈1 000–1 300 tokens cada uno: 3 base, 1 «referencia» —otro capítulo de los mismos apuntes, no un libro externo— y una 4ª base para integrar).
- Síntesis (3 base + 1 referencia): `ready` en **3 662 s**, 10 secciones, 13 unidades usadas y 12 descartadas con motivo (cabeceras YAML, títulos de capítulo, encabezados sueltos), todas con veredicto `ok`, lint `warn` (L06 referencia relativa en una sección, L09 pocas palabras), 77 832 tokens de entrada y 117 342 de salida. Por paso: inventario 1 269 s (el revisor del Core rechazó dos veces un inventario incompleto del modelo; cada rechazo costó unos 5 min de GPU), esquema 250 s, redacción 1 423 s, verificación 1 171 s.
- Integración (4ª Fuente): `ready` en **2 281 s**; mismo documento (no se crea otro), 8 unidades clasificadas e integradas, una sección nueva con aviso L09 tras agotar las 2 rondas de reparación.
- Cancelación: el Worker liberó el trabajo en curso en **8 s** (log: `cancelado … release 200`), 0 intentos gastados, build `cancelled`.
- **Tiempo frente a la estimación del plan** (2–5 h por ≈60 000 tokens, es decir 2–5 min por cada 1 000 tokens): se midieron ≈17 min por cada 1 000 tokens de material base (≈11 min sin los reintentos del inventario), unas 2–8 veces más lento. La estimación del plan es optimista con este hardware y razonamiento activo; con 100 páginas reales serían del orden de 10–17 horas, no 2–5.
- Defectos encontrados y corregidos en la prueba: título por defecto «Apunte» (ahora el nombre de la asignatura) y la generación automática posterior al build competía con los builds por prioridad (ahora es masiva, 0).

**Pendiente / límites**
- Cosmético: el informe de la UI imprime en crudo el veredicto de cada sección.
- El build de identidad se publica de forma síncrona (la petición espera a la ingesta).
- No se probó con un libro de referencia real ni con la estimación del plan a escala de 100 páginas.

**Decisiones tomadas (Propuesto → a confirmar)**
- Unidades que siguen sin tema tras `BUILD_PLAN_ROUNDS` ⇒ último tema «Material sin clasificar» (anotado en el informe).
- Esquema por bloques cuando los inventarios superan `BUILD_OUTLINE_MAX_TOKENS`: se concatenan los temas sin LLM de fusión.
- Una sección con aviso tras `BUILD_FIX_ROUNDS` no detiene el build: termina `ready` con aviso.

**Dependencias nuevas:** ninguna.

## H5 — Extractores, Fuentes y unidades (2026-11-05)

**Hecho**
- Tablas `sources` y `source_units` (migración `0005`), carpeta inmutable `courses/<slug>/sources/<id>/{original.<ext>,extracted.md}`, FTS5 (`fts_units`) y vectores (`vec_units`, diferibles) solo para Fuentes de referencia.
- Interfaz `Extractor` (C5) con `markdown_text` (md/txt, UTF-8/BOM/latin-1 con aviso) y `pdf` (pdfplumber): quita cabeceras y pies repetidos, une palabras partidas y párrafos entre páginas, detecta encabezados y tablas y **rechaza** el PDF sin capa de texto (`no_text_layer`).
- Unidades estructurales de 150–1 500 tokens sin partir `$$`, código ni tablas; la unión de las unidades recompone el texto (prueba de propiedad). Fuentes duplicadas por hash se detectan y se reutilizan.
- API `/courses/{slug}/sources`, `/sources/{id}` (C6) y pantalla «Fuentes» en la UI (varios archivos, rol base/referencia, avisos, rechazo con motivo, unidades, borrado).
- Spike S2 cerrado con PDF **sintéticos** (`docs/SPIKE-S2.md`): `pdfplumber` 6/6 con la limpieza frente a `pymupdf4llm` 2/6 (y licencia AGPL).
- Pruebas: Core 333 (+9), Worker 8.

**Pendiente de confirmar por el usuario**
- El criterio de aceptación del plan pide ≥ 3 PDF reales suyos; no los tengo. La elección de biblioteca (S2) se hizo con PDF sintéticos y debe repetirse con PDF reales.

**Decisiones tomadas (Propuesto → a confirmar)**
- Un PDF rechazado se guarda como Fuente (`extract_status=rejected`, original conservado) sin unidades, para que el usuario vea el motivo.
- El borrado de Fuentes tiene un gancho `source_in_use` (siempre falso hasta H6).

**Dependencias nuevas:** `pdfplumber` (MIT; extracción de PDF con capa de texto) y `reportlab` solo de desarrollo (PDF sintéticos en las pruebas).

## H4 — App Android autónoma (2026-11-05)

**Hecho**
- Core: `POST /flags` idempotente por UUID de cliente (`question_flags`, migración `0004`): la pregunta marcada pasa a `flagged` (tombstone en la réplica) y una segunda marca tras un rechazo la retira; `scheduler_version` opcional en `/sync/*` y `parameters.offline_rescheduling` verdadero solo si coincide con el del Core (el cursor no depende de ello); `payload_version` en el payload de pregunta.
- App: FSRS en Kotlin (`domain/Fsrs.kt`, port literal del Python, versión `flashback-fsrs-5-v1`); estado provisional (`provisional_state`) que ordena la sesión sin Core y se descarta al reconciliar; contadores y racha locales; «Marcar para revisión» (`pending_flags` + outbox, oculta la pregunta al instante); HTTP en claro permitido con aviso fuera de loopback/RFC 1918/`100.64.0.0/10`/`.local`; Room v2 con migración 1→2 no destructiva; sin administración en la app.
- Pruebas de aceptación: A1 (30 días sin Core), A2 (reconciliación contra un Core real: `RealCoreTest`, con `app/scripts/seed-core.py` y `app/scripts/test-real-core.sh`; se activa con `CORE_TEST_PYTHON`, si no se salta), A3 (vectores de oro de FSRS Python↔Kotlin), A4 (versión distinta ⇒ no replanifica), A5 (marca persistente) y una de migración. `./gradlew test lintDebug assembleDebug` pasa; Core 324, Worker 8.
- A2 destapó un fallo real del Core: H2 había retirado el campo `stale` de `/stats/overview`, que la app v1 exige; se restituye como campo obsoleto fijo a 0 (el contrato solo admite cambios aditivos) con una prueba.

**Decisiones tomadas (Propuesto → a confirmar)**
- `offline_rescheduling` lo decide el Core según el `scheduler_version` que anuncia la app en cada petición de sync.
- La respuesta de `POST /flags` es `{id, status: recorded|duplicate|unknown_question|conflict, acknowledged, question_status}`; el agrupado en lotes y `verify_flagged` quedan para H7.
- La app no instala en dispositivo/emulador en esta sesión (solo pruebas JVM, Lint y compilación de APK debug); no se hizo prueba instrumentada.

**Dependencias nuevas:** ninguna.

## H3 — Interfaz web del Core v1 (2026-11-04)

**Hecho**
- UI en el propio Core (`core/flashback_core/ui/`): FastAPI + Jinja2 + HTMX, sin Node ni CDN (HTMX 2.0.4 y KaTeX 0.16.11 servidos desde `/ui/static`).
- Login (`/ui/login`) con el token de administración en cookie `HttpOnly` + `SameSite=Strict` (`Secure` con `UI_COOKIE_SECURE`, caducidad `UI_SESSION_HOURS`); CSRF en formularios; toda ruta `/ui` sin cookie redirige al acceso. `security.py` exime `/ui` del `X-Device-Token`.
- Pantallas 1 (asignaturas, diario del Worker en solo lectura, subida mínima de `.md`/`.txt`), 4 (documentos, lint, fragmentos, reingesta), 5 (generación por documento/sección/fragmento, con confirmación extra si el lint es `error` y `LINT_ERRORS_BLOCK_GENERATION`), 6 (cola y compuerta, progreso, ETA por mediana histórica, estado del Worker, parada, reintentos, notificación del navegador) y 7 (preguntas solo lectura con filtros y detalle: fragmento, ejecución y verificaciones; LaTeX con KaTeX local).
- `docs/UI.md`: nota sobre HTMX, autenticación y mapa de rutas.
- Revisión manual con navegador real (Chromium + Playwright, capturas fuera del repo) en escritorio y móvil.
- Pruebas: Core 321 (una de humo de la UI, según la política del plan), Worker 8.

**Decisiones tomadas (Propuesto → a confirmar)**
- «Archivar» asignatura = eliminar solo si está vacía (se archiva su carpeta); no existe un estado archivado en el modelo de datos.
- El token de la cookie es el propio token admin (como dice el plan), no una sesión derivada.
- La pantalla de Fuentes con roles (H5) y el constructor (H6) no se adelantan.

**Dependencias nuevas:** `jinja2` (plantillas de la UI; decisión N17). HTMX y KaTeX se versionan como estáticos (no son dependencias Python).

## H2 — Chunker, lint, generación estricta y verificación (2026-11-04)

**Hecho**
- Chunker v3 (`CHUNKER_VERSION=3`, `services/chunker.py`): fusión de hojas hermanas bajo el mismo padre (también hacia atrás), la introducción diminuta de un padre se une a su primera hoja, sin fragmentos de solo encabezado, subdivisión con `part/parts` sin partir `$$`, código ni tablas, cabecera YAML (`title`, `language`, `build_id`) fuera del contenido. Contexto de generación solo del mismo padre (`parent_intro`, vecinos truncados). Sobre `fixtures/demo-ia`: fragmentos por debajo de `CHUNK_MIN_TOKENS` bajan del 52 % (49 de 95) a ≤ 15 %.
- Reconciliación al re-ingerir (`services/reconcile.py`): mismo encabezado + solapamiento `difflib` ≥ `CHUNK_REMAP_OVERLAP` ⇒ el fragmento antiguo pasa a `superseded`, sus preguntas quedan suspendidas y un `verify_questions` (`reverify`) las re-enlaza si el revisor las aprueba o las retira; sin sustituto ⇒ `missing` y preguntas suspendidas (reversible). Nunca se muestra «obsoleta».
- Lint L01–L12 (`services/lint.py`), `GET /documents/{id}/lint` y `POST /lint`; informe guardado en el documento al ingerir (nunca bloquea).
- Validación V1–V7 (`services/validation.py`) y esquema de generación con explicación obligatoria, sin `source_quote`.
- Estados de pregunta `pending_verification → active → flagged/suspended/retired`; tabla `verifications` sustituye a `judge_decisions` (migración `0003`); `verify_questions` y `fix_question` (un único intento, `VERIFY_FIX_ROUNDS`); dedup D12: igualdad exacta ⇒ `retired`, similitud ≥ 0,88 ⇒ candidatos para el revisor, nunca descarte por umbral. Solo `active` se publica a la app; el resto viaja como tombstone.
- Worker: manejadores `verify_questions` (rúbrica RV-1..6, `qv.verify@1`) y `fix_question` (`qg.fix@1`).
- Verificación real con el modelo local: generar → verificar ⇒ pregunta `active` (2 ejecuciones `ok`, 7 406 tokens de salida).
- Pruebas: Core 320, Worker 8.

**Decisiones tomadas (Propuesto → a confirmar)**
- Mientras el revisor re-verifica contra el texto nuevo, las preguntas del fragmento editado pasan a `suspended` (no se muestran en la app); no hay ronda de corrección en el re-enlace: `bad` ⇒ `retired`.
- Los candidatos a duplicado se calculan con embeddings; sin servidor de embeddings solo actúa la igualdad exacta.
- Se retiran los tipos `judge_qa`/`judge_dedup` y el endpoint de reversión de jueces.

**Dependencias nuevas:** ninguna.

## H1 — Worker, cola, compuerta y diario (2026-11-04)

**Hecho**
- Core: compuerta de la cola (`paused`/`run_n`/`drain`/`window`, `QUEUE_DEFAULT_MODE=paused`); `claim` con motivo (`empty`, `gate_closed`, `window_closed`, `quota_done`) y `retry_after_s`; `heartbeat` con progreso y `cancel_requested`; `fail`; `release` sin gastar intento ni cuota; `result` con `journal_entry` obligatorio, validación por JSON Schema propio y rechazo 422 `invalid_output`. Formato de error único (C6). Administración en `/admin/queue`, `/admin/queue/stop-current`, `/admin/jobs`.
- Tablas nuevas (migración `0002`): `generation_runs`, `queue_control`, `course_journal`, `course_journal_entries`, `embedding_state`; `jobs.profile/cancel_requested/progress`; `questions.run_id/origin`. Tipo `generate_chunk` → `generate_questions`; `journal_compact` compacta el diario al superar `JOURNAL_MAX_TOKENS` y el Core proyecta `output/scratchpad/course.md`.
- Embeddings: interfaz con adaptadores `ollama` y `openai` (`EMBEDDING_API`), prefijos de tarea configurables.
- `worker/` (`flashback_worker`): backend OpenAI-compatible en streaming (JSON schema obligatorio, `enable_thinking`, sin `max_tokens`), bucle con heartbeat, cancelación, presupuesto de contexto (`input_too_large`), validación con reintento, plantillas versionadas (`qg.generate@1`, `journal.compact@1`). El backend `codex_cli` queda como esqueleto para H7.
- Verificación real con `llama-server` (RTX 3060): razonamiento activo + salida restringida por esquema funcionan a la vez sin tocar el contenedor (`docs/LLM.md`). Ciclo completo Core → Worker → LLM: 1 pregunta válida con `run_id` y entrada de diario; ~32 tok/s de salida (3 245 tokens en 102 s). «Detener trabajo actual» liberó el trabajo en 11 s (límite 2 × 15 s).
- Pruebas: Core 290 (incluye humo de migraciones), Worker 8 (backend simulado: reintento de validación, cancelación, `length`, humo claim→result contra un Core en memoria).

**Decisiones tomadas (Propuesto → a confirmar)**
- `stop-current` pausa también la compuerta (`?pause=false` lo evita); si no, el Worker reclamaría el trabajo liberado de inmediato.
- `drain` vuelve a `paused` cuando la cola queda vacía; `release` devuelve la cuota en `run_n`.
- El `fail` reencola mientras queden intentos, salvo `input_too_large` (falla directo).
- El modelo de embeddings se guarda en una tabla de estado única (`embedding_state`), no por vector; `reindex-embeddings` queda pendiente (no se usa hasta H2/H5).
- Los trabajos `judge_*` y su arbitraje por banda desaparecen de la cola; los sustituye `verify_questions` en H2.
- La línea base de velocidad (≈40 tok/s) sigue siendo la medida del usuario; aquí se midieron ~32 tok/s con un prompt corto.
- `generation_runs.model` queda vacío si el perfil del Worker no declara `model`.

**Dependencias nuevas:** `jsonschema` (Core y Worker): el Core valida siempre la salida contra el mismo esquema que entrega al Worker; `httpx` y `pyyaml` en el Worker (cliente HTTP en streaming y perfiles YAML).

## H0 — Línea base, limpieza y renombrado (2026-11-04)

**Hecho**
- Renombrado del producto: `bitacora` → `flashback` (paquete Python `flashback_core`, base `flashback.db`, `es.flashback.mobile`, `FlashbackViewModel`, `FlashbackDatabase`, versión de planificador `flashback-fsrs-5-v1`, workflow de Android).
- Estructura del repositorio: `core/`, `app/`, `fixtures/demo-ia/`, `docs/` (`worker/` llega en H1).
- Retirado: `core/~/`, `ReviewReplayBase` y el conflicto `legacy_before_checkpoint`, migraciones 0001–0007 (sustituidas por una única `0001`), `docs/test-results/`, especificaciones antiguas, PWA (`PwaBackup`, paridad, migración), administración dentro de la app, `SESSION_GOAL_MINUTES`, edición manual de preguntas, sincronización inversa Markdown → preguntas, muestreo de jueces y descarte por banda de similitud (solo queda el descarte por igualdad exacta tras normalizar), tipos de material `exercise`/`exam`, resúmenes y scratchpad como artefactos (`GeneratedArtifact`; el diario llega en H1).
- Migración inicial única `0001` (DDL congelado en `0001_initial.sql` + tablas `vec0` + triggers de sync).
- Pruebas: se borran las del prototipo que cubrían lo retirado; se conservan reviews/replay/FSRS, planificación, sync móvil, estadísticas y autenticación; nueva prueba de actualización desde vacío y de humo H0 (subida y troceo de `fixtures/demo-ia`).

**Decisiones tomadas (Propuesto → a confirmar)**
- La carpeta raíz del repositorio local sigue llamándose `do-not-forget` (el remoto de GitHub no se renombra); la estructura interna sí es la de `flashback/`.
- `qwen36-turboquant-docker/` queda **fuera** del repositorio por indicación del usuario (el plan decía integrarla como `deploy/llm/`); H1 la adapta in situ y documenta el cambio.
- Los defectos 1–8 de la lista de revisión se corrigen en sus hitos (H1/H2/H4/H5/H6), no en H0, porque dependen de ellos.

**Dependencias nuevas:** ninguna.
