## @file content_versions_v1.py
# @brief Representación canónica congelada de payloads para auditar reversiones dedup.

"""Huella v1 congelada del payload para decisiones administrativas."""

import hashlib
import json


## @brief Calcula una huella estable del contenido completo de una pregunta.
# @details Ordena claves y elimina espacios de JSON antes de SHA-256. La huella deja de coincidir si cambia
# cualquier campo; no depende del orden original de claves.
# @param payload Contenido JSON de la pregunta o entidad que se procesa, sin modificar el objeto original.
# @return Cadena hexadecimal SHA-256 de 64 caracteres.
# @exception TypeError si el payload no puede serializarse como JSON.
# @note Esta representación también la usan migraciones históricas; cambiarla requiere otra versión.
def payload_hash(payload):
    # JSON canónico ignora el orden de claves; el hash ancla una reversión a ese contenido exacto.
    # Esta representación versionada también la usan migraciones y debe conservarse para datos antiguos.
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
