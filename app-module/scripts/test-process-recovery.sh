#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")/.."
task_root="$PWD"
task_python="${CORE_TEST_PYTHON:-python3}"
task_log="$(mktemp -t bitacora-android-recovery.XXXXXX)"
export CORE_TEST_PORT="${CORE_TEST_PORT:-18102}"
task_db="recovery-$($task_python -c 'import uuid; print(uuid.uuid4())').db"
"$task_python" "$task_root/scripts/isolated-core.py" >"$task_log" 2>&1 &
task_pid=$!
trap 'adb reverse --remove "tcp:$CORE_TEST_PORT" >/dev/null 2>&1 || true; kill "$task_pid" 2>/dev/null || true; wait "$task_pid" 2>/dev/null || true; rm -f "$task_log"' EXIT
"$task_python" - <<'PY'
import os, time, urllib.request
for attempt in range(100):
    try:
        with urllib.request.urlopen('http://127.0.0.1:'+os.environ['CORE_TEST_PORT']+'/health',timeout=1):
            break
    except OSError:
        time.sleep(.2)
else:
    raise SystemExit('El Core aislado no arrancó.')
PY
./gradlew assembleDebug assembleDebugAndroidTest
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r -t app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb reverse "tcp:$CORE_TEST_PORT" "tcp:$CORE_TEST_PORT"
for task_phase in prepare resume; do
    if [[ "$task_phase" == resume ]]; then adb shell am force-stop es.bitacora.mobile.debug; fi
    task_result="$(adb shell am instrument -w -r -e class es.bitacora.mobile.ProcessRecoveryTest -e coreUrl "http://127.0.0.1:$CORE_TEST_PORT" -e recoveryPhase "$task_phase" -e recoveryDb "$task_db" es.bitacora.mobile.debug.test/androidx.test.runner.AndroidJUnitRunner)"
    printf '%s\n' "$task_result"
    [[ "$task_result" == *'OK (1 test)'* ]] || exit 1
done
"$task_python" - "$task_log" <<'PY'
import json, sqlite3, sys
from pathlib import Path

events = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines() if line.startswith('{')]
data_dir = Path(next(event['path'] for event in events if event.get('event') == 'isolated-core-data'))
assert data_dir.name.startswith('bitacora-app-core-')
with sqlite3.connect('file:' + str(data_dir / 'bitacora.db') + '?mode=ro', uri=True) as connection:
    total, distinct = connection.execute('SELECT COUNT(*), COUNT(DISTINCT id) FROM review_logs').fetchone()
    assert (total, distinct) == (1, 1), (total, distinct)
print(json.dumps({'event': 'sqlite-review-check', 'reviews': total, 'unique_review_ids': distinct}))
PY
