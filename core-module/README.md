# Bitácora Core: por dónde empezar

El Core recibe los materiales de estudio, conserva las preguntas y el historial
de respuestas, y calcula cuándo conviene volver a repasar. Expone una API HTTP
para los clientes y operaciones para el worker que genera y evalúa contenido.
SQLite guarda el estado; Markdown permite conservar los materiales y leer o
editar determinadas salidas.

Para entender el código, empieza por estos documentos en este orden:

1. **[Guía del Core](docs/GUIA_DEL_CORE.md)**. Explica los datos, el arranque y
   el recorrido desde subir apuntes hasta recibir una respuesta del estudiante.
   Incluye worker, FSRS, sincronización y recuperación de archivos.
2. **[Mapa del código](docs/MAPA_DEL_CODIGO.md)**. Describe cada archivo de
   `app/`, las carpetas del módulo, las migraciones y las pruebas. Permite pasar
   de una operación concreta al archivo que la implementa.
3. **[Contrato móvil v1](docs/CORE_MOBILE_API.md)**. Detalla los campos JSON,
   los cursores y las reglas de integración del cliente.

Si quieres seguir un recorrido en el editor, abre [`app/main.py`](app/main.py),
después [`app/deps.py`](app/deps.py) y finalmente
[`app/routers/reviews.py`](app/routers/reviews.py). Desde `post_reviews`, sigue
`apply_reviews` → `replay_question` → `FSRSScheduler.schedule`. La guía explica
qué aporta cada paso y dónde se confirma el resultado.

## Ejecutar y comprobar el Core

La [instalación de la raíz](../README.md) describe cómo preparar el entorno.
El proyecto requiere Python 3.12 o posterior. Desde `core-module/`, con el
entorno activado y las dependencias instaladas:

```sh
export DATA_DIR=./data
alembic upgrade head
uvicorn app.main:app
```

`DATA_DIR` selecciona el almacén, y Alembic prepara o actualiza su esquema.
Uvicorn importa `app.main:app` y empieza a atender peticiones; no ejecuta
migraciones ni genera preguntas durante el arranque. Para actualizar un almacén
existente, sigue primero la [guía de migración y backup](docs/MIGRACION_BACKUP.md).

`GET /health` comprueba que la aplicación responde. Las demás rutas, incluidas
`/docs` y `/openapi.json`, requieren `X-Device-Token` con un token de
`DATA_DIR/devices.conf`. Los roles se explican en la guía.

Para ejecutar las pruebas desde este directorio:

```sh
python -m pytest -q --tb=short
```

Las pruebas crean almacenes temporales. Los escenarios HTTP, de migración y de
concurrencia están localizados en el [mapa de pruebas](docs/MAPA_DEL_CODIGO.md#pruebas).

## Documentación de referencia

| Documento | Cuándo consultarlo |
| --- | --- |
| [Guía del Core](docs/GUIA_DEL_CORE.md) | Entender la ejecución y el estado que deja cada operación. |
| [Mapa del código](docs/MAPA_DEL_CODIGO.md) | Localizar un archivo, una responsabilidad o una prueba. |
| [API móvil](docs/CORE_MOBILE_API.md) | Implementar peticiones, réplica local y envío de respuestas. |
| [Migración y backup](docs/MIGRACION_BACKUP.md) | Actualizar, copiar o restaurar datos persistentes. |
| [Finalización F0–F6](docs/FINALIZACION_CORE.md) | Consultar decisiones y resultados históricos de validación. |
| [C0–C1](docs/C0-C1.md) y [C2](docs/C2.md) | Consultar la evolución anterior del Core. |
| [Especificación original](core-module.md) | Conocer los requisitos de partida; para seguir el código actual, usar la guía y los contratos vigentes. |

Las guías de lectura describen la implementación del Core. Los informes de
hitos y los archivos de `docs/test-results/` conservan evidencias de sus
respectivas ejecuciones; no representan una ejecución nueva al abrir esta guía.
