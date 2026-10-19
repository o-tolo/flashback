# Migración, backup y restauración

Producción usa Alembic; `init_db` es un atajo de pruebas, no una reparación de
esquema antiguo. Nunca borrar `bitacora.db` ni ejecutar `create_all` para actualizar.

## Antes de actualizar

1. Detener el proceso Core y cualquier herramienta que edite apuntes. Esto fija
   también el filesystem: SQLite backup por sí solo no congela archivos Markdown.
2. Conservar versión del código/dependencias y una copia completa de DATA_DIR.
   La BD WAL se copia con la API backup, no copiando solo `bitacora.db` abierto.

Ejemplo desde el entorno del Core, destino nuevo fuera del origen:

```sh
export DATA_DIR=/ruta/bitacora-data
python - /ruta/backup-bitacora <<'PY'
import os, shutil, sqlite3, sys
from pathlib import Path

source = Path(os.environ['DATA_DIR']).resolve()
destination = Path(sys.argv[1]).resolve()
if not (source / 'bitacora.db').is_file():
    raise SystemExit('No existe la BD de origen')
if destination == source or destination.is_relative_to(source):
    raise SystemExit('El destino debe estar fuera del origen')
shutil.copytree(source, destination, ignore=shutil.ignore_patterns(
    'bitacora.db', 'bitacora.db-wal', 'bitacora.db-shm'))
with sqlite3.connect((source / 'bitacora.db').as_uri() + '?mode=ro', uri=True) as old:
    with sqlite3.connect(destination / 'bitacora.db') as new:
        old.backup(new)
print(destination)
PY
```

El destino contiene apuntes originales, proyecciones, artefactos, tokens y BD
consistente, incluidas tablas vec0, logs, grupos y cursores. No se deduce un
backup completo de una exportación móvil, que solo contiene una proyección parcial.

## Actualizar

Desde `core-module/`, con el entorno de dependencias activado y DATA_DIR correcto:

```sh
alembic current
alembic upgrade head
alembic current
```

No arrancar código nuevo contra esquema antiguo. `EMBEDDING_DIM` debe coincidir
con la dimensión con que se crearon las tablas vec0. Cambiar el servicio remoto
o apagarlo no requiere recrear vectores ni impide repasar.

Las revisiones 0001/0002/0003 mantienen sus IDs. 0001 usa SQL histórico congelado;
0002 hace backfill con columnas históricas, sin importar modelos posteriores.
0004 añade versión FSRS y checkpoints conservadores; 0005 añade grupos/réplica y
registra el catálogo inicial sin tocar estados/logs/vectores. Las revisiones
posteriores se detallan en `FINALIZACION_CORE.md`. 0006 conserva artefactos
Markdown reparables en SQLite y limpia únicamente vectores de material no vigente.
0007 añade versiones de artefactos y huellas de reversiones dedup. Artefactos
anteriores conservan contenido/revisión inicial y se reemplazan desde un nuevo
job con snapshot; las reversiones antiguas se anclan al contenido actual.

Las pruebas `test_migration_matrix.py` abren backups y comparan UUID, contenido,
relaciones, estados, reseñas y ambos vec0 antes y después de upgrade desde cada
revisión antigua. También comprueban WAL, foreign keys y repetición de upgrade.

## Restaurar o volver al código anterior

Restaurar siempre en un directorio nuevo y usar la versión de código compatible
con ese backup. Conservar el DATA_DIR anterior hasta verificar la copia. No usar
downgrade como sustituto de un backup: se rechaza si perdería checkpoints o grupos
configurados. Alembic/SQLite no promete revertir un fallo de disco durante DDL;
ante migración interrumpida, recuperar la copia completa, no borrar tablas a mano.

Al restaurar una copia del Core actual y volver a conectar móviles, renovar la
época de sincronización antes de arrancar. Así un cursor de una historia posterior
al backup no salta cambios con secuencias reutilizadas tras la restauración:

```sh
python - <<'PY'
import secrets, sqlite3, uuid
from app.config import Settings

with sqlite3.connect(Settings().db_path) as connection:
    connection.execute('UPDATE sync_meta SET epoch=?,secret=? WHERE id=1',
                       (str(uuid.uuid4()), secrets.token_hex(32)))
PY
```

Los clientes conservarán la outbox y repetirán bootstrap tras 400/410. Las reseñas
que sobrevivieron en el backup seguirán siendo idempotentes por UUID. Las que no
estén en él podrán reenviarse; no se debe borrar la outbox al reemplazar catálogo.

Comprobar integridad con la conexión del Core (carga sqlite-vec):

```sh
python - <<'PY'
from app.config import Settings
from app.db import make_engine

engine = make_engine(Settings())
with engine.connect() as connection:
    assert connection.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    assert connection.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
    assert connection.exec_driver_sql('PRAGMA journal_mode').scalar() == 'wal'
    print(connection.exec_driver_sql('SELECT vec_version()').scalar())
engine.dispose()
PY
```

Consultar y reparar proyecciones pendientes por los endpoints admin de integridad.
No se ejecutan rescan ni generación al arrancar. Rescan debe invocarse manualmente
cuando se hayan cambiado los Markdown; reparar proyecciones no vuelve a inferir.
