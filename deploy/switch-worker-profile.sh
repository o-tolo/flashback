#!/usr/bin/env bash
# Cambia entre el modelo local y Codex sin editar archivos a mano.
# Uso: deploy/switch-worker-profile.sh local|codex [--restart]
set -euo pipefail
config_dir="${FB_CONFIG_DIR:-$HOME/.config/flashback}"
target=${1:-}
case "$target" in local|codex) ;; *) echo "Uso: $0 local|codex [--restart]" >&2; exit 2 ;; esac
file="$config_dir/worker-profiles.$target.yaml"
[[ -f $file ]] || { echo "No existe $file. Copia el ejemplo de deploy/ y ajústalo." >&2; exit 1; }
env_file="$config_dir/worker.env"
if grep -q '^WORKER_PROFILES_FILE=' "$env_file"; then
  sed -i "s|^WORKER_PROFILES_FILE=.*|WORKER_PROFILES_FILE='$file'|" "$env_file"
else
  echo "WORKER_PROFILES_FILE='$file'" >> "$env_file"
fi
echo "Worker configurado con: $file"
if [[ ${2:-} == --restart ]]; then systemctl --user restart flashback-worker.service && echo "Worker reiniciado."; fi
