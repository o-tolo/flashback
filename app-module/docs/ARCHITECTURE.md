# Arquitectura de Bitácora Mobile

## Frontera y decisiones

Aplicación independiente Vue 3, TypeScript estricto, Vite, Vue Router y Dexie.
Pinia contiene únicamente avisos, estado de sincronización y estado visual
transitorio. IndexedDB conserva catálogo, sesiones y respuestas. No hay FSRS
local, OAuth, telemetría, scripts remotos ni dependencia del worker.

La selección `weighted-finish-v1` reproduce el dominio Python con enteros
`BigInt`: convierte pesos decimales y exponentes a racionales exactos, compara
productos cruzados y evita recorrer prefijos históricos. Las fechas usan zonas
IANA con `Intl` y ordinal gregoriano. La recuperabilidad solo ordena candidatos;
no modifica estabilidad, dificultad, vencimiento ni última respuesta.

```text
src/
  app/          arranque, rutas, estado observable, instalación y shell
  api/          HTTP autenticado, errores y validadores Zod
  domain/       modelos, MCQ, presupuestos y planning/ puro
  db/           esquema Dexie, repositorios y réplica por generaciones
  sync/         coordinador, lease, bootstrap/deltas y outbox
  sessions/     transacciones de respuesta/avance y reloj visible
  components/   Markdown seguro y estado de sincronización
  views/        conexión, inicio, preparación, repaso, resultados,
                asignaturas/grupos, sincronización y ajustes
  stores/       estado de UI en Pinia
  styles/       tokens, temas, responsive y accesibilidad
tests/          dominio, componentes, IndexedDB y navegador compilado
scripts/        iconos reproducibles e integración aislada con Core real
public/         iconos locales y favicon
docs/           contratos, despliegue, pruebas y guía
```

La UI llama a servicios y repositorios. Las vistas no contienen consultas
IndexedDB ni lógica de planificación. Los modelos de API se validan antes de
mutar el catálogo. Se rechazan protocolo, versión de selección, scheduler,
identidades y estados incompatibles con un mensaje recuperable.

## IndexedDB y migraciones

Base `bitacora-mobile`, versión 2. La versión 1 define los stores; la 2 añade
índices al archivo sin transformar UUID ni payloads. La prueba de migración abre
una base v1 con pendientes, actualiza a v2 y compara el contenido conservado.

| Store | Contenido y claves |
| --- | --- |
| replicaRecords | `[generation+entity+id]`, revisiones y tombstones; índices de generación, entidad, curso y grupo |
| replicaMeta | generación activa, servidor, protocolo, parámetros, cursor opaco, uso diario y fechas |
| bootstrapState | generación en staging, fase, continuación y progreso recuperable |
| reviewSessions | UUID, servidor, criterios, orden, opciones, selección, tiempo y estado durables |
| reviewOutbox | UUID y payload original; servidor, intentos, error y estados pending/sending/needs_attention |
| archivedOutcomes | ACK, rechazos o archivo explícito; evidencia de conciliación y cómputo diario |
| preferences | preferencias visuales, conexión review y snapshots de estadísticas |
| leases | propietario y caducidad del único escritor de sincronización |

El token review se guarda en `preferences.connection`; no tiene protección
criptográfica frente al JavaScript de este origen. El token admin existe solo en
memoria de la pantalla de administración y desaparece al salir de ella. Nunca
sustituye al token review.

## Bootstrap y deltas

El bootstrap escribe una generación nueva sin exponer material parcial al
planificador. Cada página guarda registros y continuación en la misma
transacción. Una página vacía con `has_more=true` sigue descargándose. Las
referencias a cursos o grupos pueden llegar después de sus preguntas.

Al acabar bootstrap, el cliente usa exclusivamente `changes_cursor` para
conciliar el watermark. Solo después de la última página de cambios activa la
generación y elimina el staging en una transacción. Una caída conserva el catálogo
anterior y permite continuar la descarga desde la última página confirmada.

Los deltas sustituyen registros completos o guardan tombstones. Revisiones iguales
o anteriores no escriben. Datos y cursor se confirman juntos. Un 400/410 válido
inicia una generación nueva, manteniendo outbox y sesiones. Una recuperación que
falla dos veces seguidas deja un error visible; no entra en un bucle infinito.

La limpieza de generaciones consulta catálogo activo/staging y borra generaciones
obsoletas dentro de una transacción con comprobación del lease. No toca respuestas
ni sesiones. Nunca hay `fetch` dentro de una transacción IndexedDB.

## Outbox y coordinación

Orden de cada ronda: subir pendientes, descargar bootstrap/deltas hasta el final,
conciliar ACK y consultar estadísticas canónicas. Los eventos de apertura, foco,
visibilidad y red se agrupan; hay botón manual y backoff exponencial con
`Retry-After`. `navigator.onLine` no decide si el Core responde.

Web Locks impide sincronizadores simultáneos en Chromium. También se utiliza un
lease IndexedDB, incluso cuando existe Web Locks: en navegadores sin esa API es
el mecanismo de exclusión. Cada transacción crítica comprueba propietario y
caducidad; un proceso suspendido que perdió el lease no puede confirmar cambios.
Las expiraciones imposibles tras atrasar el reloj permiten recuperar un dueño
caído. Las peticiones tienen timeout y abort. Los estados `sending` se recuperan
al adquirir el bloqueo de instalación.

Solo se envían entradas del servidor de la conexión actual. El payload contiene
exactamente los cinco campos del contrato. ACK se aplica por `review_id`, aunque
los outcomes lleguen desordenados. Pérdida de ACK conserva la entrada y reenvía el
mismo UUID. `conflict` no se reintenta automáticamente. Los errores de autorización,
scheduler o protocolo pausan intentos automáticos hasta reconectar o reintentar
explícitamente. Los rechazos definitivos son visibles y exportables.

Un ACK no basta para volver a seleccionar la pregunta: permanece excluida hasta
terminar los deltas posteriores. Los presupuestos suman pendientes y ACK aún sin
conciliar. Tras conciliación dejan de sumarlos sobre `daily_usage`. En un día local
nuevo offline no se reutilizan contadores del día anterior. Los contadores locales
son provisionales y nunca reemplazan estadísticas o rachas canónicas.

## Sesiones y temporizador

Una sesión guarda el orden completo y las opciones barajadas antes de mostrar la
primera pregunta. La respuesta guarda outbox y feedback en una transacción; el
avance requiere respuesta confirmada localmente o una omisión por retirada.
Varias pestañas y doble toque comparten la comprobación del índice actual y el
UUID de interacción ya guardado. No se modifica una selección respondida.

El tiempo efectivo usa `performance.now()` mientras la pregunta está visible y la
pestaña tiene foco. Se pausa durante feedback, blur y ocultación; se guarda cada
cinco segundos y al salir. Un cierre abrupto puede perder los últimos segundos
de tiempo visible, pero nunca añade horas de segundo plano ni cambia un payload
ya enviado. `reviewed_at` es el reloj absoluto UTC al confirmar.

Las bajas conocidas omiten preguntas sin responder; los snapshots respondidos y
su outbox permanecen. Las sesiones activas pueden pausarse y retomarse sin nuevo
azar. El historial visible muestra las 50 sesiones más recientes; los registros
durables continúan en IndexedDB. El archivo elimina confirmaciones conciliadas
de más de 90 días; conserva conflictos, rechazos y evidencia no conciliada.

## PWA, seguridad y rendimiento

Workbox precachea recursos estáticos, iconos y fuentes locales, y responde a
navegaciones SPA offline. No contiene reglas runtime para HTTP autenticado y
excluye `/api` de la navegación fallback. IndexedDB es la única réplica de datos.
La actualización se ofrece al usuario y se bloquea mientras se guarda o sincroniza.
No borra ni recrea la base. No se depende de Background Sync.
El registro nativo permite aplazar el reload en cada pestaña, incluso si otra
activa el worker. Antes de recargar se espera una barrera detrás de las
transacciones de respuesta, tiempo y réplica; la activación nunca fuerza un
reload durante esas escrituras. El E2E mantiene una transacción abierta en otra
pestaña y comprueba que la actualización espera su finalización.

Markdown desactiva HTML; bloquea imágenes remotas, enlaces JavaScript y extensiones
de KaTeX con confianza. KaTeX conserva MathML para accesibilidad. Los enlaces
externos abren con `noopener noreferrer`. La CSP de despliegue usa scripts del
propio origen; permite estilos inline por el renderizado matemático. No hay
scripts inline ni fuentes de terceros.

Catálogo y payloads se leen al planificar y al cambiar cursor, no en cada render.
El resumen de biblioteca se memoriza por generación/cursor; las sesiones y
contadores se actualizan con `liveQuery` entre pestañas. Las páginas de réplica
tienen hasta 100 registros y los envíos hasta 500 reseñas. La selección está
acotada a 500 preguntas por sesión. El editor, documentos, generación, worker,
flashcards y planificación FSRS offline quedan fuera del módulo.

Referencias de implementación: [transacciones Dexie](https://dexie.org/docs/Dexie/Dexie.transaction()),
[actualización con aviso en Vite PWA](https://vite-pwa-org.netlify.app/guide/prompt-for-update.html).
