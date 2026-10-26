#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
task_root="$(cd "$(dirname "$0")/.." && pwd)"
task_python="${CORE_TEST_PYTHON:-python3}"
task_log="$(mktemp -t bitacora-android-core.XXXXXX)"
export CORE_TEST_PORT="${CORE_TEST_PORT:-18100}"
export CORE_TEST_URL="http://127.0.0.1:$CORE_TEST_PORT"
export CORE_TEST_NOW="2026-03-29T12:00:00Z"
"$task_python" "$task_root/../app-module-web-legacy/scripts/isolated-core.py" >"$task_log" 2>&1 &
task_pid=$!
trap 'kill "$task_pid" 2>/dev/null || true; wait "$task_pid" 2>/dev/null || true; rm -f "$task_log"' EXIT
"$task_python" - <<'PY'
import os, time, urllib.request
for attempt in range(100):
    try:
        with urllib.request.urlopen(os.environ['CORE_TEST_URL']+'/health', timeout=1):
            break
    except OSError:
        time.sleep(.2)
else:
    raise SystemExit('El Core aislado no arrancó; comprobar las dependencias Python.')
PY
cd "$task_root"
./gradlew testDebugUnitTest --tests es.bitacora.mobile.RealCoreTest --rerun-tasks
