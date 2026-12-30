# Grafo de conocimiento — estado de la implementación

Rama `feat/grafo-conceptos`. Este documento describe **lo que existe**; el plan de diseño con las decisiones y su razonamiento (`GRAFO.md`, fuera del
repositorio) queda como histórico. Los cambios de cada etapa están en [CHANGELOG.md](CHANGELOG.md).

## Qué es y por qué

El pipeline anterior generaba preguntas **por fragmento**: respuestas cortas, demasiado específicas y sin contexto («¿qué bloque usa cada ronda de DES?»
presupone que ya sabes qué es DES). Ahora la unidad es el **nodo conceptual**: una idea con nombre, afirmación (`claim`, hasta ~5 líneas) y cita literal
del apunte, que declara de qué otros nodos depende (`requires`). Cada nodo tiene como máximo **una pregunta** MCQ (artefacto). Una pregunta nueva no
entra en el repaso hasta que se ha acertado una vez la de cada concepto del que depende.

## Modelo

| Tabla | Contenido |
| --- | --- |
| `nodes` | `id`, `name`, `claim`, `semantic_type` (`definition`, `property`, `procedure`, `comparison`, `formula`, `fact`), `status`, `provenance` (`text`, `inferred`, `external`), `duplicate_of`, `reject_reason`, `run_id`, `course_id`, `chunk_id`, `embedded_at`, `draft` (estado intermedio del pipeline). |
| `node_aliases`, `node_subjects`, `node_evidence` | Nombres alternativos (`extracted`/`learned`), sujetos declarados por el extractor y su resolución, y una fila por cita literal. |
| `node_edges` | `requires` (bloquea), `related` y `contradicts` (simétricas, se guardan una vez). Sin ciclos: `add_edge` lo comprueba. |
| `vec_nodes` | Índice sqlite-vec sobre `nombre: claim` (`google/embeddinggemma-2`, 768 d). |
| `questions.node_id` | Índice único `(node_id, type)`: una pregunta por nodo. `questions.prerequisites` y `questions.attention` son lo que se publica a la app. |
| `question_states.unlocked_at`, `last_correct` | Primer acierto (monótono) y resultado de la última respuesta; los deriva `replay.apply_progress` del historial. |

Ciclo de vida del nodo: `candidate` → (`duplicate` | `rejected` | `active`); `stub` (concepto citado por otros pero sin definición) → `active` por adopción;
`suspended` está reservado para cuando se retiren todas sus evidencias. Un `duplicate` no se fusiona: se descarta y su nombre queda como alias y su cita
como evidencia del existente.

## Pipeline

```
graph extract ──► extract_nodes (LLM) ──► duplicado exacto y cita literal (sin LLM)
   ──► embeddings + judge_nodes (solo si hay vecinos ≥ T) ──► verify_nodes (LLM)
   ──► aristas, sujetos y stubs ──► link_parents (padres de los nodos huérfanos) ──► adopt_stub ──► verify_nodes
   ──► node_question ──► verify_questions ──► (fix_question ──► verify_questions)
```

El avance lo hace el propio Core al recibir cada resultado (`services/nodes.py`, `links.py`, `verification.py`); `graph advance` es la red de seguridad.

| Trabajo | Perfil | Prompt | Qué hace |
| --- | --- | --- | --- |
| `extract_nodes` | generate | `nodes.extract@4` | Nodos del fragmento (con contexto del apartado anterior y siguiente); divide ideas independientes. |
| `judge_nodes` | verify | `nodes.judge@1` | Por cada candidato con vecinos por encima de T: `same`, `distinct`, `detail_of`, `parent_of`, `contradicts`. |
| `verify_nodes` | verify | `nodes.verify@2` | Juzga el claim contra el fragmento (no contra la cita). Categorías: `unsupported`, `not_self_contained`, `multiple_ideas`, `trivia`, `wrong_type`, `other`. |
| `link_parents` | generate | `nodes.link@1` | Padre de cada nodo huérfano que no es definición, con recuperación híbrida (vectores + BM25 + encabezado). |
| `adopt_stub` | generate | `nodes.adopt@3` | Define los stubs: cita del apunte → deducido de los hijos → conocimiento general (`GRAPH_EXTERNAL_PARENTS`). |
| `node_question` | generate | `qg.node@4` | Una pregunta por nodo, agrupadas por fragmento y lote. |
| `verify_questions` / `fix_question` | verify / generate | `qv.verify@3` / `qg.fix@3` | Verificación y corrección en lote. Las marcas del usuario corrigen en lotes de 1. |

Reglas que conviene recordar:
- **Resolución de nombres sin LLM**: `entity_key` (sin tildes, signos, artículo inicial ni plural: «Sistemas expertos» = «Sistema experto»). Solo participan nodos `active` y `stub`.
- **Coste**: cada llamada gasta unos 12,7k tokens de entrada aunque el contenido sea pequeño, por eso todo se agrupa por lotes (`NODE_QUESTION_BATCH`, `LINK_PARENTS_BATCH`, `GRAPH_ADOPT_BATCH`, `VERIFY_FIX_BATCH`).
- **Verificación**: un nodo se verifica una vez; las aristas no se aplican hasta que se verifica. Los padres adoptados `inferred`/`external` se verifican sin fragmento (su evidencia son sus hijos) y su pregunta nace activa con la etiqueta «estate atento».
- **Preguntas atascadas**: todo `node_question` verifica las que dejaron esperando los anteriores del fragmento, y `flush_waiting_questions` (en `graph advance` y al fallar un trabajo) recoge las que se quedaron sin verificación.

## Bloqueo y selección (`weighted-finish-v3`, enfriamiento en `weighted-finish-v4`)

- **Prerrequisitos efectivos** (`services/prerequisites.py`): por pregunta, la lista de preguntas **activas** de las que depende; un padre sin pregunta activa (stub, sin pregunta, retirada) es transparente y se mira a sus padres. Se recalcula solo, antes de cada commit que toque nodos, aristas o preguntas de nodo, y se publica en el feed (`prerequisite_question_ids`).
- **Desbloqueo**: el primer acierto de la pregunta del padre (`unlocked_at`); es monótono y la reconciliación entre dispositivos es el mínimo.
- **Selección**: una pregunta *nueva* queda fuera mientras algún prerrequisito presente en el catálogo no tenga `unlocked_at`. Si la última respuesta de un hijo fue incorrecta y su padre inmediato no se repasó después, ese padre es elegible aunque su `due` sea futuro (nunca abuelos; FSRS no cambia). Las funciones puras (`planning.blocked_new`, `planning.failure_due`) tienen vectores portables en `core/tests/fixtures/planning_v1.json` que la app reproduce igual.
- **App**: calcula un estado provisional local (`provisional_progress`) y el desbloqueo es inmediato en la siguiente planificación, sin conexión. Contrato completo en `core/docs/CORE_MOBILE_API.md`.
- **Enfriamiento (`weighted-finish-v4`, v3 más esto)**: una pregunta repasada hace menos de 24 h (`COOLDOWN`, ventana deslizante desde `last_review`) está *enfriada* y no compite con los repasos ni con las nuevas: solo rellena lo que quede del presupuesto, y dentro de cada grupo sale la repasada hace más tiempo primero. Un acierto ya se programa a ≥ 1 día, así que el efecto recae en los fallos (FSRS los vuelve a vencer a los 10 minutos y, como los repasos van antes que las nuevas, volvían en la sesión siguiente) y en los padres vencidos por propagación. Se deja a propósito `AGAIN_DELAY` en 10 minutos: es lo que mantiene elegible a una fallida cuando no queda nada más. `planning.is_cooled` y `Planning.isCooled` + vectores portables (`selection_cases` con `now_unix` y `last_review_unix`).
- **Orden de despliegue**: primero el APK nuevo y después el Core (un APK anterior rechaza `weighted-finish-v3` y `weighted-finish-v4`). Las versiones anteriores de la selección siguen disponibles con `SELECTION_VERSION` y no usan el grafo.

## Operar el grafo

```bash
flashback-core migrate                                  # 0009 (grafo) y 0010 (desbloqueo y prerrequisitos en el feed)
python deploy/embedding-server/server.py --port 11435   # google/embeddinggemma-2 en CPU (torch, torchvision, Pillow)
flashback-core reindex-embeddings --embed               # si cambia el modelo o la dimensión: vacía y vectoriza fragmentos y preguntas en lotes (~5 min para 518 fragmentos en CPU)
flashback-core backup                                   # obligatorio antes de vaciar las preguntas
flashback-core graph reset-questions --yes [--course <slug>]   # D15: borra las preguntas anteriores, su estado y su historial (de todas las asignaturas, o solo de una)
flashback-core graph extract --course <slug> [--heading "Capítulo 3"] [--limit N] [--force]
flashback-core graph advance                            # embeddings pendientes, preguntas sin crear o sin verificar, consolidación
flashback-core graph stats                              # métricas en JSON
flashback-core graph refresh                            # recalcula prerrequisitos y etiquetas (normalmente automático)
```

El Worker necesita un perfil `generate` y `verify`; con Codex exige `allow_external: true` porque el contenido sale del equipo. Los trabajos del grafo son lotes más largos que una pregunta suelta: en el Capítulo 3 tardaron de 5 a 14 s de media y 23 s como máximo (`node_question`), con la prueba usando `generate.timeout_s: 150`; un perfil de 40 s deja poco margen en documentos mayores. Ajustes (`core.env`):

| Variable | Valor por defecto | Para qué |
| --- | --- | --- |
| `NODE_JUDGE_THRESHOLD` / `NODE_JUDGE_MAX_CANDIDATES` | 0,88 / 6 | Similitud mínima entre claims para que decida el juez y vecinos que se le entregan. Calibrado con 473 pares de `ia`. |
| `NODE_MAX_PER_CHUNK` | 8 | Nodos máximos por fragmento. |
| `NODE_QUESTION_BATCH`, `LINK_PARENTS_BATCH`, `GRAPH_ADOPT_BATCH`, `VERIFY_FIX_BATCH` | 6 | Tamaño de lote de cada tipo de trabajo. |
| `GRAPH_LINK_PARENTS`, `LINK_CANDIDATES_NODES`, `LINK_CANDIDATES_CHUNKS`, `LINK_EXCERPT_CHARS` | true, 5, 5, 400 | Consolidación de padres y su recuperación. |
| `GRAPH_EXTERNAL_PARENTS` | true | Permite adoptar un stub con conocimiento general del LLM como último recurso. |
| `VERIFY_FIX_ROUNDS` | 1 | Correcciones automáticas antes de retirar una pregunta. |
| `GENERATION_NEIGHBOR_CHARS` | 1200 | Contexto contiguo (apartado anterior y siguiente) para extraer y verificar. |
| `SELECTION_VERSION` | `weighted-finish-v4` | Algoritmo de selección que publica el Core. |
| `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | `http://127.0.0.1:11435`, `google/embeddinggemma-2`, 768 | Servidor de embeddings. |
| `EMBEDDING_BATCH`, `EMBEDDING_TIMEOUT_S` | 8, 30 | Fragmentos por petición al vectorizar en bloque; en CPU una petición con 32 ya tarda ~20 s. |

## Salud del grafo

`flashback-core graph stats`, `GET /admin/graph` (rol `admin`) y la página `/ui/graph` (solo lectura) devuelven las mismas métricas
(`services/graph_health.py`, solo SQL): nodos por estado y stubs pendientes; procedencia y proporción de «estate atento»; veredictos del juez; descartes por motivo;
forma (hojas, nodos con hijos, concentradores, profundidad media y máxima, nodos por fragmento, raíces con y sin sujeto, raíces que no son definiciones);
tipos semánticos y proporción de `fact`; nodos con una o varias fuentes; aristas (y cuántas decidió `link_parents`); preguntas (por estado, sin pregunta activa,
retiradas, **atascadas**, nuevas y **bloqueadas**); trabajos abiertos o fallidos; y tokens por tipo de trabajo y por fuente desde el primer nodo.
Mide la forma, no la calidad de cada nodo: eso sigue necesitando revisar una muestra.

Referencia (Capítulo 3 de `ia`, 10 fragmentos, `qv.verify@2`): 43 nodos activos, 42 preguntas, 26 de ellas con prerrequisitos (todas empiezan bloqueadas), 4 raíces
que no son definiciones, 83 llamadas y 1,22 M de tokens de entrada (la ejecución anterior al agrupado gastó 2,02 M en 141 llamadas).

## Pendiente y límites conocidos

- **Parámetros sin calibrar del todo**: `LINK_CANDIDATES_*`, `LINK_PARENTS_BATCH`, `NODE_QUESTION_BATCH`, `GRAPH_ADOPT_BATCH`, `VERIFY_FIX_BATCH`. El juez pierde las paráfrasis entre gallego y castellano (una pareja con distinto idioma no se detecta como duplicada).
- **Un nodo con la pregunta retirada** (tras `VERIFY_FIX_ROUNDS` correcciones) no se regenera: el índice único `(node_id, type)` y `enqueue_node_questions` lo impiden. Es la causa de los nodos activos sin pregunta.
- **Conflictos** (`contradicts`): ambos nodos conviven con la etiqueta `conflict`; no hay resolución automática. La marca «Marcar para revisión» sobre una de las dos preguntas es el cauce existente.
- **Alcance global**: un solo grafo entre asignaturas, con la asignatura de la evidencia primaria en `Question.course_id`. La salud del grafo no se filtra por asignatura.
- **Una pregunta sustituida** (`replaces_id`) no hereda `unlocked_at`.
- **No se vuelcan los nodos a disco** (hoy se vuelcan las preguntas, `flush_questions`).
- **Un trabajo que caduca por «max intentos agotados»** en `claim` no dispara la red de seguridad de preguntas atascadas; lo recoge `graph advance`.
- La app no se ha probado en dispositivo (`connectedDebugAndroidTest`); los tests unitarios, el lint, la compilación y `RealCoreTest` contra este Core sí.
- Fuera de alcance por ahora: extensión de navegador y lector de PDF/EPUB como fuentes, otros tipos de artefacto, fusión masiva de nodos y resolución manual de conflictos.
