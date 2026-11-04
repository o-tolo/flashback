"""Genera casos adicionales a partir del planificador real del Core, sin abrir su BD."""
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[2]
source = root / "core/flashback_core/services/planning.py"
target = root / "app/app/src/test/resources/core-weighted-3-2-1.json"
with TemporaryDirectory(prefix="flashback-planning-fixtures-") as data_dir:
    os.environ["DATA_DIR"] = data_dir
    sys.path.insert(0, str(root / "core"))
    from flashback_core.services.planning import weighted_group_at

    weights = {2: 3.0, 7: 2.0, 19: 1.0}
    indices = list(range(36)) + [99, 100, 10**12, 10**80]
    result = {
        "source": "core/flashback_core/services/planning.py::weighted_group_at",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "weights": weights,
        "indices": indices,
        "expected_group_ids": [weighted_group_at(weights, index) for index in indices],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
