# Instalación y operación

Flashback necesita Python 3.12 o posterior y espacio escribible para SQLite,
fuentes y copias. En Debian 13 y Linux Mint 22 / Ubuntu 24.04 instala Python,
el módulo venv y pip con:

```bash
sudo apt update
sudo apt install python3 python3-venv python3-pip
python3 --version
```

Si `python3` es anterior a 3.12, instala Python 3.12 o posterior con sus módulos
venv y pip; el instalador también prueba `python3.12`. Se necesitan acceso a los
paquetes Python y herramientas de compilación si alguna dependencia no ofrece
un paquete binario para tu arquitectura. El servicio de embeddings corre en CPU
junto al Core; sus valores predeterminados apuntan a un servidor de formato OpenAI
en `http://127.0.0.1:11435` con `google/embeddinggemma-2` (Apache-2.0, 768 dimensiones,
prefijo de similitud simétrica `task: sentence similarity | query: `). El servidor de
referencia está en `deploy/embedding-server/server.py` (necesita `torch`, `torchvision`,
`sentence-transformers>=6.1` y `transformers`, en un entorno aparte del Core; descarga
unos 1,5 GB la primera vez y se ejecuta en float32). Cambiar de modelo o de dimensión exige
`flashback-core reindex-embeddings` con las nuevas variables `EMBEDDING_*`; la ausencia del
servidor deja embeddings pendientes sin bloquear el repaso.

**Como servicio de usuario.** `deploy/systemd/flashback-embeddings.service` es la plantilla (`@EMBEDDINGS_DIR@`). Copia `server.py` y un venv con `torch` (CPU), `torchvision`,
`sentence-transformers`, `fastapi` y `uvicorn` a `~/.local/share/flashback-embeddings/` (`venv/` y `server.py`), renderiza la unidad en `~/.config/systemd/user/` y ejecuta
`systemctl --user enable --now flashback-embeddings`. La unidad fija `HF_HUB_OFFLINE=1`: la primera vez el modelo debe estar ya en `~/.cache/huggingface` (arranca el servidor una vez sin esa variable para descargarlo).

**Vectorizar tras cambiar de modelo.** `flashback-core reindex-embeddings --embed` vacía los vectores y vectoriza fragmentos y preguntas en lotes de `EMBEDDING_BATCH` (8). Hace falta porque en
CPU (~2 fragmentos/s) una sola petición con todos los fragmentos de un documento supera `EMBEDDING_TIMEOUT_S` (30 s): el cliente devuelve «sin vector» y esos fragmentos quedaban sin vectorizar
(sin sus vectores, `link_parents` recupera chunks solo por BM25 y encabezado).

## Con el instalador

Desde la raíz de una copia del repositorio, con tu usuario habitual:

```bash
./deploy/install.sh --with-worker
```

El script crea un entorno en `~/.local/share/flashback`, guarda los datos en
`~/flashback-data`, migra la base y prepara `~/.config/flashback/`. Crea un
admin y un worker si aún no existen: **copia los tokens nuevos cuando aparecen**;
no vuelven a imprimirse al repetir el script. El admin sirve para acceder a la
UI y el worker queda también en `worker.env`. `devices.conf` en el directorio de
datos conserva los tokens; protege ese directorio y las copias. El resumen de
instalación y los dos archivos `.env` tienen permisos 600. El script no escribe
los tokens en un registro ni los pide como argumentos de la línea de comandos;
no redirijas su salida a un registro compartido.

Opciones: `--prefix RUTA`, `--data-dir RUTA`, `--host IP`, `--port PUERTO`,
`--no-systemd`, `--with-worker` y `--yes`. Los valores de host y puerto por
defecto son `127.0.0.1` y `8000`. Para acceder desde la tailnet usa la IP de
Tailscale como se explica en [NETWORK.md](NETWORK.md). El script reutiliza los
dispositivos existentes y conserva el YAML y las opciones del Worker ya
editadas; si cambia el destino del Core, revisa `CORE_URL` en `worker.env`.
Usa las mismas opciones de rutas al repetirlo.

Con systemd de usuario disponible, habilita y reinicia el Core. Pregunta antes
de `loginctl enable-linger` (o lo acepta con `--yes`), para mantener el Core sin
una sesión abierta. Instala también la unidad del Worker pero no la habilita ni
la arranca: la GPU solo trabaja cuando tú lo decides. `--no-systemd` omite estas
operaciones; si falta el gestor de usuario, se avisa y se puede arrancar a mano.

## Instalación manual

Desde la raíz, para las rutas predeterminadas:

```bash
python3 -m venv "$HOME/.local/share/flashback"
"$HOME/.local/share/flashback/bin/python" -m pip install ./core ./worker
mkdir -p "$HOME/flashback-data"
export DATA_DIR="$HOME/flashback-data"
"$HOME/.local/share/flashback/bin/flashback-core" migrate
"$HOME/.local/share/flashback/bin/flashback-core" devices add admin --name administrador
"$HOME/.local/share/flashback/bin/flashback-core" devices add worker --name trabajador
"$HOME/.local/share/flashback/bin/flashback-core" doctor
"$HOME/.local/share/flashback/bin/uvicorn" flashback_core.main:app --host 127.0.0.1 --port 8000
```

Anota los tokens al crearlos; `devices list` solo los muestra enmascarados.
Para un Worker manual crea un `worker.env` privado (`chmod 600`), con
`CORE_URL`, `WORKER_TOKEN`, `WORKER_ID` y, si usas el YAML de
[ejemplo](../deploy/worker-profiles.example.yaml), `WORKER_PROFILES_FILE` con
su ruta absoluta. El backend del YAML tiene su propia `base_url`; si no usas
YAML, omite `WORKER_PROFILES_FILE` y ajusta `LLM_BASE_URL`. Puedes usar el
instalador con `--no-systemd` para generar estos archivos. Después, en otra
terminal y sin escribir el token en el historial:

```bash
set -a
. "$HOME/.config/flashback/worker.env"
set +a
"$HOME/.local/share/flashback/bin/python" -m flashback_worker
```

Para ejecutar manualmente el Core con la configuración del instalador, carga
`core.env` de la misma forma y ejecuta el `uvicorn` anterior usando el host y
puerto configurados. Detén cada proceso con Ctrl+C.

## LLM y primer arranque

El servidor LLM está en una carpeta **aparte**, `qwen36-turboquant-docker/`,
fuera de este repositorio. Consulta [LLM.md](LLM.md) y las instrucciones de esa
carpeta. En el PC con GPU instala [Docker Engine](https://docs.docker.com/engine/install/)
y el [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
según sus guías oficiales; inicia el contenedor LLM siguiendo su propia receta.
No confundas ese contenedor con el Docker opcional del Core. El backend local
del Worker usa por defecto `http://127.0.0.1:8080/v1`.

1. Abre `http://127.0.0.1:8000/ui/` o la URL elegida e inicia sesión con el
   token admin. En **Asignaturas**, crea una asignatura.
2. En ella, sube material Markdown o texto; en **Fuentes** también puedes subir
   PDF con capa de texto. Selecciona fuentes y prepara una construcción según
   [BUILDER.md](BUILDER.md); pide generación desde la UI cuando corresponda.
3. En **Cola**, abre la compuerta con el modo y límites deseados. Está pausada
   inicialmente. La cola puede conservar trabajo mientras el Worker está parado.
4. Arranca el servidor LLM y luego el Worker cuando desees usar la GPU:

   ```bash
   systemctl --user start flashback-worker.service
   ```

   Consulta el progreso en Cola. Para detenerlo usa
   `systemctl --user stop flashback-worker.service`; cerrar la compuerta es un
   control independiente. La interfaz se describe en [UI.md](UI.md).
5. Para Android crea un token separado con rol `review` y configúralo en la app:

   ```bash
   "$HOME/.local/share/flashback/bin/flashback-core" devices add review --name movil --data-dir "$HOME/flashback-data"
   ```

   Ajusta las rutas si elegiste otras. Véase [NETWORK.md](NETWORK.md).

## Core opcional con Docker

Desde la raíz, con Docker y Compose ya instalados:

```bash
docker compose -f deploy/docker/compose.yaml build
docker compose -f deploy/docker/compose.yaml run --rm core flashback-core migrate
docker compose -f deploy/docker/compose.yaml run --rm core flashback-core devices add admin --name administrador
docker compose -f deploy/docker/compose.yaml run --rm core flashback-core devices add worker --name trabajador
docker compose -f deploy/docker/compose.yaml up -d
```

Copia los tokens cuando se muestran. La imagen usa el usuario 10001 y el volumen
persistente `flashback-data` en `/data`; el puerto se publica en `127.0.0.1` por
defecto. Para una IP de Tailscale, define `FLASHBACK_BIND_HOST` en el entorno de
Compose. El servicio escucha dentro del contenedor en `0.0.0.0` y la publicación
limita la interfaz del host. Para un bind mount alternativo, el directorio debe
ser escribible por UID 10001. El Worker y los embeddings se configuran aparte;
`127.0.0.1` dentro del contenedor no es el host, por lo que hay que proporcionar
al Core una URL de embeddings alcanzable desde su red. No guardes tokens en la
imagen ni en Compose. No ejecutes a la vez dos Core sobre el mismo volumen.

## Actualización y desinstalación

Antes de actualizar, conserva una copia externa y sigue [BACKUP.md](BACKUP.md).
Con systemd, detén el Worker y el Core; actualiza tu copia del repositorio y
vuelve a ejecutar el instalador con las mismas opciones. Reinstala los paquetes,
aplica migraciones y reinicia el Core; vuelve a arrancar el Worker solo cuando
quieras. Para Docker, detén el servicio, reconstruye la imagen, ejecuta
`docker compose -f deploy/docker/compose.yaml run --rm core flashback-core migrate`
y vuelve a levantarlo. Comprueba que los datos y las copias están intactos.

Para desinstalar, detén y deshabilita el Core y detén el Worker con
`systemctl --user stop flashback-worker.service` y
`systemctl --user disable --now flashback-core.service`. Elimina las dos unidades
de `~/.config/systemd/user/`, ejecuta `systemctl --user daemon-reload` y elimina
el prefijo y `~/.config/flashback/` si ya no los necesitas. **Conserva** el
directorio de datos hasta tener una copia verificada; borrarlo elimina la base,
fuentes y credenciales. Docker conserva el volumen tras `docker compose down`;
su eliminación borra los datos. Si activaste linger solo para Flashback puedes
deshacerlo con `loginctl disable-linger "$USER"`.

## Diagnóstico

`flashback-core doctor --data-dir RUTA` comprueba versión Python, sqlite-vec,
FTS5, escritura y espacio del directorio, existencia de admin, migraciones y
antigüedad de copias. Intenta comprobar el servicio de embeddings configurado,
`LLM_BASE_URL` si está presente y Tailscale si está instalado. Los avisos no
son una prueba funcional completa; la URL LLM configurada con `/v1` puede no
responder en la ruta `/health` que consulta doctor. Comprueba el servidor con
la herramienta de [LLM.md](LLM.md).

- **No hay sesión systemd:** usa `--no-systemd` y arranca a mano; consulta
  `systemctl --user status flashback-core.service` y `journalctl --user -u flashback-core.service` si existe el gestor.
- **La UI no abre:** verifica host, puerto, estado del Core y `/health`. Para acceso
  remoto comprueba la VPN y la dirección de escucha.
- **Worker sin trabajo:** comprueba `CORE_URL`, token, perfiles, servidor LLM y
  compuerta de Cola. Consulta `journalctl --user -u flashback-worker.service`.
- **Migraciones o base:** comprueba permisos y espacio; para recuperación usa
  [BACKUP.md](BACKUP.md) y detén el Core antes de restaurar.
- **Embeddings pendientes:** comprueba URL, API, modelo y dimensión en `core.env`
  y reinicia el Core. Un cambio de modelo o dimensión requiere seguir las
  indicaciones de reindexado de [BACKUP.md](BACKUP.md).

## Actualizar a la versión con grafo de conceptos

1. **Instala primero el APK** y después actualiza el Core: el Core publica `weighted-finish-v4` y un APK anterior lo rechaza (`ProtocolException`; conserva su réplica y sus respuestas).
2. Haz una copia (`flashback-core backup`) y `flashback-core migrate`: aplica `0009` (tablas del grafo) y `0010` (desbloqueo y prerrequisitos en el feed móvil, que se vuelve a capturar). Los móviles hacen un bootstrap nuevo porque cambia `selection_version`.
3. Levanta el servidor de embeddings (`deploy/embedding-server/server.py`) y comprueba `EMBEDDING_*` en `core.env`; el grafo necesita `google/embeddinggemma-2` (768 dimensiones). Si cambias de modelo: `flashback-core reindex-embeddings`.
4. Tras cambiar de modelo de embeddings, `flashback-core reindex-embeddings --embed` (el servidor debe estar arriba).
5. Para estrenar el grafo sobre apuntes ya ingeridos, sigue [GRAFO.md](GRAFO.md#operar-el-grafo): `graph reset-questions` borra las preguntas anteriores y su historial (con `--course <slug>`, solo los de esa asignatura), así que exige la copia previa y `--yes`.
