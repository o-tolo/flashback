# Copias y restauración

`DATA_DIR` es la unidad completa de respaldo: contiene `flashback.db`, `devices.conf`, cursos y fuentes originales, además de `backups/`. Las copias descritas aquí permanecen en el mismo dispositivo; copie periódicamente **todo DATA_DIR a otro soporte**, preferiblemente cifrado y con los permisos protegidos. Contiene preguntas, material privado y tokens. Compruebe que puede restaurarlo.

- `backups/db/*.sqlite`: copia consistente SQLite, incluidos sus índices vec0, cada 72 h por defecto. Se comprueba al iniciar y al llegar cada petición; se conservan cinco. Es una instantánea de la base, no de archivos externos.
- `backups/questions/*.jsonl`: instantánea de todas las preguntas después de confirmar cambios. Se conservan 30; el límite predeterminado de 60 s agrupa cambios y conserva una marca pendiente hasta el siguiente evento, el cierre normal o `backup`. Una interrupción brusca durante ese intervalo puede perder el último volcado. Los datos confirmados siguen en SQLite. Cada línea lleva `format_version: 1` y `payload_version`. Los cambios futuros del formato deben ser aditivos; si no lo son, una migración debe reescribir los datos antiguos.
- `backups/reviews/reviews.jsonl`: historial de solo añadir con un registro por id confirmado, flush y fsync. Un fallo de disco se registra y no cancela el repaso: puede quedar sin copia; vigile los errores en el registro. `backup_runs` registra éxitos y errores; Ajustes muestra edad y aviso desde 96 h o si falta una copia. Una instalación sin repasos no tiene aún ese diario.

Los intervalos y retenciones se configuran mediante `BACKUP_DB_INTERVAL_H`, `BACKUP_DB_KEEP`, `BACKUP_QUESTIONS_KEEP`, `BACKUP_QUESTIONS_MIN_INTERVAL_S` y `BACKUP_STALE_WARN_H`. Este último debe ser mayor que el intervalo de base. Forzar ambas instantáneas: `python -m flashback_core.cli backup --data-dir /ruta/datos`. `doctor` comprueba el estado de la instalación.

## Restaurar

1. Detenga el Core y conserve una copia independiente de los archivos disponibles. No restaure con procesos escribiendo en el mismo DATA_DIR.
2. Recupere `devices.conf` y `courses/` de la copia completa cuando estén disponibles. Elija una instantánea SQLite y, si existe, el diario `reviews.jsonl` más reciente.
3. Ejecute `python -m flashback_core.cli restore --data-dir /ruta/datos --db /ruta/copia.sqlite --reviews /ruta/reviews.jsonl`. Omita `--reviews` si no dispone de él. Si existe `flashback.db`, añada `--force`: la base existente y sus archivos WAL/SHM se mueven a `archive/`. La copia y el replay se verifican antes de sustituir la base.
4. Ejecute `python -m flashback_core.cli migrate --data-dir /ruta/datos` y `python -m flashback_core.cli doctor --data-dir /ruta/datos`. Arranque el Core y revise las preguntas y los repasos. Si necesita reconstruir vectores, ejecute `reindex-embeddings`; se marcan pendientes y no se llama al servidor durante el comando.

La restauración incorpora reviews ausentes por id y reproduce el historial de cada pregunta afectada con el planificador versionado; falla si el diario referencia preguntas inexistentes o una versión no disponible. No se fusionan automáticamente preguntas posteriores a la instantánea. Si un diario contiene reviews de preguntas que aún no existían en esa base, necesita una instantánea más reciente o recuperar esas preguntas por separado.

## Qué permite recuperar cada copia

Una copia completa de DATA_DIR conserva base, fuentes, dispositivos y archivos. Solo SQLite conserva preguntas y repasos hasta el instante de la copia, pero no fuentes originales, documentos ni tokens externos. SQLite más el diario de reviews recupera además repasos posteriores de preguntas presentes en la instantánea. Solo el JSONL de preguntas conserva su contenido y procedencia declarada, pero no el historial, FSRS, asignaturas completas ni archivos: no hay importador automático de ese JSONL. Solo el diario de reviews no permite reconstruir las preguntas ni sus relaciones y requiere una base compatible. Las copias guardadas en el mismo disco no protegen frente a su pérdida.
