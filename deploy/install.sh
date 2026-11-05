#!/usr/bin/env bash
# Instalación de usuario; los secretos se crean y se muestran sin activar trazas.
set +x
set -euo pipefail
umask 077

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
prefix="$HOME/.local/share/flashback"
data_dir="$HOME/flashback-data"
config_dir="$HOME/.config/flashback"
host=127.0.0.1
port=8000
use_systemd=1
with_worker=0
assume_yes=0
usage() {
  cat <<'HELP'
Uso: deploy/install.sh [--prefix RUTA] [--data-dir RUTA] [--host IP] [--port PUERTO]
                         [--no-systemd] [--with-worker] [--yes]
--yes acepta habilitar linger; el Worker siempre se arranca manualmente.
HELP
}
while (($#)); do
  case "$1" in
    --prefix|--data-dir|--host|--port)
      (($# >= 2)) || { echo "Falta el valor de $1" >&2; exit 2; }
      case "$1" in
        --prefix) prefix=$2 ;; --data-dir) data_dir=$2 ;; --host) host=$2 ;; --port) port=$2 ;;
      esac
      shift 2 ;;
    --no-systemd) use_systemd=0; shift ;;
    --with-worker) with_worker=1; shift ;;
    --yes) assume_yes=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[[ $port =~ ^[0-9]{1,5}$ ]] && ((10#$port >= 1 && 10#$port <= 65535)) || { echo 'Puerto inválido' >&2; exit 2; }
port=$((10#$port))
[[ $host =~ ^[a-zA-Z0-9.:_-]+$ ]] || { echo 'Host inválido' >&2; exit 2; }
prefix=$(realpath -m -- "$prefix")
data_dir=$(realpath -m -- "$data_dir")
config_dir=$(realpath -m -- "$config_dir")
for path in "$prefix" "$data_dir" "$config_dir"; do
  case "$path" in *[\$\%\"\'\\]*|*$'\n'*|*$'\r'*) echo 'Las rutas no pueden contener comillas, barra inversa, $, % ni saltos de línea.' >&2; exit 2 ;; esac
done

python=python3
if ! command -v "$python" >/dev/null || ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
  if command -v python3.12 >/dev/null && python3.12 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
    python=python3.12
  else
    echo 'Se necesita Python >= 3.12. Instálalo y añade: sudo apt install python3-venv python3-pip' >&2
    exit 1
  fi
fi
mkdir -p -- "$prefix" "$data_dir" "$config_dir"
chmod 700 "$config_dir"
if [[ ! -x $prefix/bin/python ]]; then
  if ! "$python" -m venv "$prefix"; then
    echo 'No se pudo crear el venv. Instala: sudo apt install python3-venv python3-pip' >&2
    exit 1
  fi
fi
if ! "$prefix/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 12))' || ! "$prefix/bin/python" -m pip --version >/dev/null; then
  echo 'El venv necesita Python >= 3.12 y pip. Instala: sudo apt install python3-venv python3-pip; corrige o recrea el venv.' >&2
  exit 1
fi
"$prefix/bin/python" -m pip install "$repo/core"
if ((with_worker)); then "$prefix/bin/python" -m pip install "$repo/worker"; fi
cli="$prefix/bin/flashback-core"
"$cli" migrate --data-dir "$data_dir"
# devices list valida el archivo antes de leerlo y no imprime secretos completos.
"$cli" devices list --data-dir "$data_dir" >/dev/null
for role in admin worker; do
  token=''
  if [[ -f $data_dir/devices.conf ]]; then
    token=$(awk -v role="$role" '$1 !~ /^#/ && NF == 2 && $2 == role {print $1; exit}' "$data_dir/devices.conf")
  fi
  if [[ -z $token ]]; then
    token=$("$cli" devices add "$role" --name "flashback-$role" --data-dir "$data_dir")
    printf 'Token %s nuevo (se muestra una sola vez): %s\n' "$role" "$token"
  else
    printf 'Ya existe un dispositivo %s; se conserva.\n' "$role"
  fi
  if [[ $role == worker ]]; then worker_token=$token; fi
done
unset token
if [[ ! -e $config_dir/worker-profiles.yaml ]]; then
  cp -- "$repo/deploy/worker-profiles.example.yaml" "$config_dir/worker-profiles.yaml"
  chmod 600 "$config_dir/worker-profiles.yaml"
fi
url_host=$host
[[ $host == 0.0.0.0 || $host == :: ]] && url_host=127.0.0.1
if [[ $url_host == *:* ]]; then url_host="[$url_host]"; fi
export FB_CONFIG_DIR="$config_dir" FB_PREFIX="$prefix" FB_DATA_DIR="$data_dir" FB_HOST="$host" FB_PORT="$port" FB_URL_HOST="$url_host" FB_WORKER_TOKEN="$worker_token"
"$prefix/bin/python" - <<'PY'
import os
from pathlib import Path

config = Path(os.environ['FB_CONFIG_DIR'])
def update(path, values, preserve=()):
    lines = path.read_text(encoding='utf-8').splitlines() if path.exists() else []
    found = set()
    result = []
    for line in lines:
        key = line.split('=', 1)[0].strip() if '=' in line and not line.lstrip().startswith('#') else ''
        if key in values:
            if key in found:
                continue
            found.add(key)
            if key not in preserve:
                line = f"{key}='{values[key]}'"
        result.append(line)
    for key, value in values.items():
        if key not in found:
            result.append(f"{key}='{value}'")
    path.write_text('\n'.join(result) + '\n', encoding='utf-8')
    path.chmod(0o600)

update(config / 'core.env', {'DATA_DIR': os.environ['FB_DATA_DIR'], 'FLASHBACK_HOST': os.environ['FB_HOST'], 'FLASHBACK_PORT': os.environ['FB_PORT']})
update(config / 'worker.env', {
    'CORE_URL': f"http://{os.environ['FB_URL_HOST']}:{os.environ['FB_PORT']}",
    'WORKER_TOKEN': os.environ['FB_WORKER_TOKEN'],
    'WORKER_ID': 'flashback-worker',
    'WORKER_PROFILES_FILE': str(config / 'worker-profiles.yaml'),
    'LLM_BASE_URL': 'http://127.0.0.1:8080/v1',
}, preserve=('CORE_URL', 'WORKER_ID', 'WORKER_PROFILES_FILE', 'LLM_BASE_URL'))
summary = config / 'install-summary.txt'
summary.write_text(f"Prefijo: {os.environ['FB_PREFIX']}\nDatos: {os.environ['FB_DATA_DIR']}\nCore: http://{os.environ['FB_URL_HOST']}:{os.environ['FB_PORT']}\nCredenciales: devices.conf en el directorio de datos; Worker en worker.env.\n", encoding='utf-8')
summary.chmod(0o600)
PY
unset FB_WORKER_TOKEN worker_token

if ((use_systemd)); then
  unit_dir="$HOME/.config/systemd/user"
  mkdir -p -- "$unit_dir"
  export FB_REPO="$repo" FB_UNIT_DIR="$unit_dir"
  "$prefix/bin/python" - <<'PY'
import os
from pathlib import Path
for name in ('flashback-core.service', 'flashback-worker.service'):
    source = Path(os.environ['FB_REPO']) / 'deploy/systemd' / name
    content = source.read_text(encoding='utf-8').replace('@PREFIX@', os.environ['FB_PREFIX']).replace('@CONFIG_DIR@', os.environ['FB_CONFIG_DIR'])
    (Path(os.environ['FB_UNIT_DIR']) / name).write_text(content, encoding='utf-8')
PY
  if command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user daemon-reload
    systemctl --user enable flashback-core.service
    systemctl --user restart flashback-core.service
    # Nunca se habilita ni se arranca automáticamente el Worker.
    if command -v loginctl >/dev/null; then
      linger=0
      if ((assume_yes)); then linger=1
      elif [[ -t 0 ]]; then
        read -r -p '¿Habilitar linger para mantener el Core sin sesión abierta? [s/N] ' answer
        [[ $answer == [sS] || $answer == [sS][iI] ]] && linger=1
      fi
      if ((linger)); then loginctl enable-linger "$(id -un)" || echo 'No se pudo habilitar linger; revisa loginctl.' >&2; fi
    fi
  else
    echo 'No hay gestor systemd de usuario disponible; unidades instaladas, inicia el Core manualmente.' >&2
  fi
fi
printf '\nDiagnóstico del Core:\n'
if ! (set -a; . "$config_dir/core.env"; "$cli" doctor --data-dir "$data_dir"); then echo 'Doctor detectó errores; consulta la salida anterior.' >&2; fi
printf '\nUI: http://%s:%s/ui/\n' "$url_host" "$port"
printf 'En Cola, abre la compuerta; consulta %s\n' "$repo/docs/INSTALL.md"
if ((with_worker && use_systemd)); then
  echo 'Arranca el Worker cuando quieras: systemctl --user start flashback-worker.service'
elif ((with_worker)); then
  printf 'Arranca el Worker con: set -a; . "%s/worker.env"; set +a; "%s/bin/python" -m flashback_worker\n' "$config_dir" "$prefix"
else
  echo 'Para instalar el Worker, repite con --with-worker; después arráncalo manualmente.'
fi
