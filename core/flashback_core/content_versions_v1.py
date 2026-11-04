## @file content_versions_v1.py
# @brief Representación canónica congelada de payloads para auditar reversiones dedup.

"""Huella v1 congelada del payload para decisiones administrativas."""

import hashlib
import json


## @brief Calcula una huella estable del contenido completo de una pregunta.
# @details Serializa el payload con claves ordenadas y sin espacios antes de calcular SHA-256.
# @param payload Contenido JSON completo de la pregunta que se quiere identificar.
# @return Cadena hexadecimal SHA-256 de 64 caracteres.
# @exception TypeError si el payload no puede serializarse como JSON.
# @note Esta representación también la usan migraciones históricas; cambiarla requiere otra versión.
def payload_hash(payload):
    # Ordenamos las claves de JSON para comparar el contenido aunque cambie su orden de entrada.
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
