# Arquitectura Android

## Responsabilidades

`ui` contiene pantallas Material 3 y navegación Compose; `presentation` coordina
eventos y expone `StateFlow` desde un `AndroidViewModel`. La UI no llama al cliente
HTTP ni ejecuta SQL. `Repository` publica flujos Room y concentra los casos de uso.
`domain` contiene selección, MCQ y modelos de sesión; no contiene un scheduler.

`CoreApi` utiliza exclusivamente Ktor con motor OkHttp y kotlinx.serialization.
`SyncCoordinator` controla el envío, bootstrap, deltas y estadísticas bajo un
`Mutex` compartido por toda la instalación. `CoroutineWorker` usa trabajo único,
conectividad requerida y backoff exponencial. La actividad y los callbacks de red
solicitan trabajo; una red conectada no acredita acceso al Core.

El refresco periódico de 15 minutos y los disparadores de primer plano son
best-effort. Doze, batería o una detención forzada pueden posponer el trabajo.
No hay servicio foreground, wakelocks propios, cuentas ni telemetría. WorkManager
conserva sus permisos normales `WAKE_LOCK` y `RECEIVE_BOOT_COMPLETED` para tareas
acotadas y recuperación tras reiniciar. Se elimina del manifest fusionado el
servicio foreground heredado, que esta app no utiliza.

## Persistencia

Room v1 utiliza SQLite transaccional. El esquema exportado se conserva en
`app/schemas/es.bitacora.mobile.data.local.BitacoraDatabase/1.json`.

| Tabla | Contenido e índices |
| --- | --- |
| `replica` | PK generación/entidad/ID; revisión y tombstone; índices generación/entidad/curso y grupo; JSON tipado por registro |
| `metadata` | Réplica activa, staging, vinculación lógica, estadísticas y control persistente de reintentos |
| `sessions` | Estado/servidor/fecha indexados; snapshot versionado con pregunta, opciones y feedback inmutables |
| `outbox` | UUID, servidor, pregunta, sesión, instante y estado consultables; payload inmutable |
| `outcomes` | ACK/rechazo/archivo, conciliación y participación en el presupuesto |

Los JSON anidados representan una pregunta o un snapshot de sesión. Los campos
usados para identidad, selección de generaciones, envío y estado tienen columnas
e índices propios; no se almacena toda la aplicación en un único documento.

DataStore conserva endpoint, ID lógico, tema, filtros, tamaño de sesión y movimiento
reducido. El token review vive en un archivo `AtomicFile` cifrado AES-GCM con una
clave Android Keystore, dentro de `noBackupFilesDir`. El token admin solo permanece
en memoria de la pantalla de administración y se olvida al abandonarla.

## Transacciones que conservamos

1. Confirmar una respuesta inserta la outbox y actualiza el snapshot en una sola
   transacción. La UI muestra feedback después del commit. Si falla la escritura,
   no se confirma ni se permite avanzar.
2. Cada página aplica revisiones y cursor juntos. Una revisión menor o igual se
   ignora; los tombstones conservan su revisión.
3. Bootstrap escribe una generación staging, reanuda desde el último cursor y
   consume el watermark de cambios. La última página delta activa la generación.
   El catálogo anterior sigue disponible durante la reconstrucción.
4. Los outcomes se validan como conjunto completo por `review_id` antes del ACK.
   Archivar y retirar de outbox ocurre en la misma transacción.
5. El ACK no desbloquea una pregunta: la última página delta concilia los UUID
   capturados antes de la descarga y actualiza los presupuestos confirmados.
6. La vinculación lógica y la guardia de pendientes se escriben bajo la misma
   transacción que un cambio de Core. Una sesión con identidad anterior no puede
   confirmar respuestas en el nuevo Core.

Las peticiones HTTP se hacen fuera de transacciones Room. Los cambios de conexión,
resets, importaciones y sincronización comparten el mutex. Las respuestas usan
transacciones cortas y verifican la vinculación de Room, sin esperar toda la ronda
de red para guardarse.

## Sesiones y reloj

La selección conserva `weighted-finish-v1`, el slot ordinal del día y los
desempates por ID. Usamos `BigInteger` y el decimal original de `weight` del JSON:
convertirlo de nuevo desde `Double` puede cambiar empates, por ejemplo con `1e23`.
`Instant` conserva la precisión de las fechas del Core. La curva de recuerdo solo
ordena candidatos; nunca modifica `QuestionState` ni calcula la próxima fecha.

Opciones y distractores se persisten al crear la sesión. Doble pulsación,
recreación de Activity y reanudación reutilizan ese snapshot. Las preguntas
retiradas se omiten si no tenían respuesta; las ya respondidas conservan su contenido.

`VisibleTimer` usa `SystemClock.elapsedRealtime`, mide solo la pregunta interactiva
y guarda checkpoints cada cinco segundos, además de pausa/confirmación. Un cierre
brusco puede perder hasta el último intervalo de tiempo sin checkpoint; las
respuestas confirmadas no dependen de ese intervalo. En rotación se conserva el
temporizador pausado en el ViewModel para evitar partir de un snapshot atrasado.

## Markdown y seguridad

Markwon y JLatexMath renderizan Markdown y fórmulas mediante vistas/drawables
Android, con fuentes y motor incluidos en el APK. No hay WebView ni recursos de
red para renderizar. Hay negritas, listas, tablas, código y matemáticas inline/bloque.
Se adapta `$…$` de la PWA al delimitador inline de Markwon, conservando el código.
No se instala el plugin HTML ni un cargador de imágenes remotas. Los enlaces solo
abren HTTP(S) en una aplicación externa; las extensiones LaTeX de enlaces/HTML o
imágenes no se ejecutan. Las fórmulas reciben el color del tema oscuro/claro.

El renderer se reutiliza por contexto, tamaño y color, con un executor compartido
de dos hilos para matemáticas. Referencia: [Markwon LaTeX](https://noties.io/Markwon/docs/v4/ext-latex/).

## Evolución y recuperación

Esta es la primera versión pública Room (v1). No se habilita
`fallbackToDestructiveMigration`: una versión de esquema desconocida falla y
conserva la BD. Cada versión futura debe añadir una migración explícita y probarla
contra este esquema antes de publicarse. Auto Backup y transferencia automática
se excluyen para BD, preferencias y secretos. La recuperación usa exportación
manual de reseñas, reautenticación y nueva descarga del catálogo.
