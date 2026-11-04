#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
./gradlew test lintDebug assembleDebug assembleDebugAndroidTest
if [[ "${RUN_DEVICE_TESTS:-0}" == 1 ]]; then ./gradlew connectedDebugAndroidTest; fi
if [[ "${RUN_CORE_TESTS:-0}" == 1 ]]; then ./scripts/test-real-core.sh; fi
