#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
CORE_TEST_PYTHON="${CORE_TEST_PYTHON:-/home/usuario/dev/flashback-tmp/.venv-core/bin/python}" ./gradlew testDebugUnitTest --tests '*RealCoreTest*' --rerun-tasks
