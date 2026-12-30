# Flashback

Flashback es un sistema personal de repaso espaciado. El Core conserva el
contenido y el historial; la app Android repasa sin conexión y sincroniza con
él; el Worker ejecuta trabajos de generación y verificación mediante un LLM.
La interfaz administrativa se sirve en `/ui/`. El servidor LLM es un proyecto
separado y no está incluido aquí.

De cada apunte se extraen conceptos con su cita literal y sus prerrequisitos, que
forman un [grafo de conocimiento](docs/GRAFO.md). La pregunta de un concepto no se
estrena hasta que se han acertado las de los conceptos que necesita.

![Mapa del grafo por niveles, con datos de demostración](docs/img/mapa-grafo.png)

El repositorio contiene las piezas del plan H0–H8, incluidas las herramientas de
operación y despliegue de H8. La instalación limpia y las pruebas con el hardware
y los datos de cada usuario deben verificarse en el entorno de destino; consulta
el registro y las notas de cada módulo para conocer su estado y límites.

## Primeros pasos

Sigue [Instalación y operación](docs/INSTALL.md) para Debian 13 o Linux Mint 22,
y [Red y Tailscale](docs/NETWORK.md) para conectar la app. El instalador puede
preparar el Worker, que se arranca manualmente cuando se desea usar la GPU.

## Módulos

| Ruta | Contenido |
| --- | --- |
| [core/](core/) | API FastAPI, SQLite y sqlite-vec, cola, sincronización, copias e interfaz web. |
| [worker/](worker/) | Proceso Python que reclama trabajos y llama a backends LLM. |
| [app/](app/) | App Android con Room, repaso offline y sincronización. |
| [fixtures/](fixtures/) | Datos y materiales para pruebas. |
| [deploy/](deploy/) | Instalador, unidades systemd de usuario, perfiles y Core opcional en Docker. |
| [docs/](docs/) | Guías de operación, módulos y registro de cambios. |

## Documentación

- [Instalación](docs/INSTALL.md) y [red](docs/NETWORK.md).
- [Copias y restauración](docs/BACKUP.md), [constructor](docs/BUILDER.md),
  [interfaz web](docs/UI.md) y [verificación](docs/VERIFY.md).
- [Servidor LLM externo](docs/LLM.md) y [registro de cambios](docs/CHANGELOG.md).
- [App Android](app/README.md) y [Core](core/README.md).

El diseño y las decisiones están en «Flashback — Plan de implementación», que
se mantiene fuera de este repositorio.
