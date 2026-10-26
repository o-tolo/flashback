# Integración con Core

La fuente de verdad es el árbol `core-module` inspeccionado, incluido su contrato
`docs/CORE_MOBILE_API.md`, DTO, OpenAPI efectivo y tests. No había un ZIP del Core
en el workspace. Los cambios previos del usuario en ese módulo se han conservado.

## Rutas utilizadas

| Operación | Contrato |
| --- | --- |
| Verificar conexión | GET `/stats/overview`, autenticado; `/health` no valida el token |
| Catálogo inicial | GET `/sync/bootstrap?limit=100[&cursor=…]` |
| Cambios | GET `/sync/changes?limit=100&cursor=…` |
| Reseñas | POST `/reviews`, cuerpo `{reviews:[{id,question_id,correct,elapsed_ms,reviewed_at}]}`, lotes de hasta 500 |
| Estadísticas | GET `/stats/overview`, GET `/stats/streak` |
| Grupos | POST `/review-groups`, PUT `/review-groups/{id}`: `{name,weight,enabled}` |
| Eliminar grupo | DELETE `/review-groups/{id}?reassign_to={id}`; General (1) protegido |
| Reasignar curso | PUT `/courses/{slug}/review-group`: `{group_id}` |

Cada petición incluye `X-Device-Token`. Admin sustituye temporalmente esa cabecera
para su escritura; la sincronización posterior vuelve a utilizar review. No se
siguen redirecciones ni se registran cabeceras/cuerpos en logs HTTP. Timeout de
petición/socket: 15 s; conexión: 10 s; cancelación de coroutines propagada.
Si una conexión TCP reutilizada se cierra, el cliente reintenta un GET una sola
vez. No repite automáticamente POST/PUT/DELETE administrativos. Los reintentos de
reseñas siguen controlados por la outbox y conservan UUID/payload.

## Validación y estados

Se validan protocolo 1, scheduler `bitacora-fsrs-5-v1`, selección
`weighted-finish-v1`, `offline_rescheduling=false`, 19 pesos FSRS, IANA timezone,
cuotas, UUID, fechas con zona, estados de pregunta, identidad del registro y
tombstones antes de aplicar una página. Se conserva el límite de enteros seguros
de la PWA (`2^53−1`). Los campos desconocidos del Core se toleran; las versiones o
estructuras requeridas incompatibles detienen la aplicación de datos.

Se aceptan páginas vacías con cursor válido. `has_more=false` termina la ronda,
no la sincronización futura. `changes_cursor` de bootstrap es obligatorio al final.
Un cursor repetido con `has_more=true` es incompatible.

| Respuesta | Acción local |
| --- | --- |
| `applied` / `duplicate` | Archivar ACK; bloquear pregunta hasta delta final |
| `unknown_question` | Archivar rechazo visible; no contar como repaso confirmado |
| `conflict` | `needs_attention`; conservar UUID/payload y evitar reenvío automático |
| 400/410 de cursor reconocido | Reconstruir staging, máximo dos reinicios por ronda |
| 401/403 | Pausar automatismo; permitir renovar token y reintento manual |
| 409 `scheduler_version_unavailable` | Pausar sin modificar reseñas |
| 422 | Volver a pending salvo índices rechazados, que pasan a atención; sin índices, todo el lote |
| Timeout, pérdida ACK, 429, 503, 5xx | Conservar y reintentar con backoff; respetar `Retry-After` |

Los `sending` de un proceso anterior se recuperan como pending bajo el escritor
único. Los outcomes pueden llegar desordenados, pero deben cubrir exactamente
los UUID del lote. Una respuesta incompleta no produce ACK parcial.

## Identidad y presupuestos

Core v1 no publica un ID estable. Android crea un UUID lógico independiente de la
ruta del servidor. Al cambiar URL exige declarar explícitamente si es el mismo
Core o uno distinto. El segundo caso exige resolver la outbox anterior; sesiones
e historial conservan su `serverId` y nunca se envían a otra instalación.

El presupuesto combina el último `daily_usage` con reseñas locales del mismo
servidor y día en `USER_TIMEZONE`. Cuenta preguntas nuevas únicas, conserva ACK
provisional hasta conciliación y no suma dos veces lo confirmado en Core. Si cambia
el día offline, el cupo es provisional y no reutiliza contadores del día anterior.

## Límites conservados

La app no incluye FSRS, ejecución de modelos, administración completa del Core,
flashcards, lector de libros ni recuerdo asistido. La estimación de recuerdo usa
la curva publicada solo para ordenar. No garantiza calendarios exactos de varios
días sin Core. Se conserva la normalización MCQ de la PWA; el `casefold` de Python
puede diferir para caracteres Unicode excepcionales o cadenas de pura puntuación.
Los fixtures canónicos y la selección HTTP real verifican el conjunto soportado.
