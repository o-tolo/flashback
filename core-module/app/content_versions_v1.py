"""Huella v1 congelada del payload para decisiones administrativas."""

import hashlib
import json


def payload_hash(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
