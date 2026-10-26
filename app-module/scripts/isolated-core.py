"""Arranca el Core con datos temporales y reloj fijado al inicio de la prueba Android."""
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import os
import sys

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

source = Path(__file__).resolve().parents[2] / "app-module-web-legacy/scripts/isolated-core.py"
spec = importlib.util.spec_from_file_location("legacy_isolated_core", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.NOW = datetime.now(timezone.utc)
module.main()
