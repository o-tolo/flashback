#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Python con el Core instalado (`pip install -e core`); por defecto, el entorno que propone core/README.md
CORE_TEST_PYTHON="${CORE_TEST_PYTHON:-$PWD/../core/.venv/bin/python}" ./gradlew testDebugUnitTest --tests '*RealCoreTest*' --rerun-tasks
