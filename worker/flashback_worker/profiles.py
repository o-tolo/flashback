"""Construcción de backends para los perfiles con manejador."""
import logging

from .backends.codex_cli import CodexCLIBackend
from .backends.openai_chat import OpenAIChatBackend

JOB_PROFILES = {"generate_questions": "generate", "journal_compact": "build", "verify_questions": "verify", "fix_question": "generate",
                "build_inventory": "build", "build_outline": "build", "build_refs": "build",
                "build_section": "build", "build_integrate": "build", "build_fix": "build", "verify_notes": "verify", "verify_flagged": "verify"}


def build_backends(profiles):
    result = {}
    for name in set(JOB_PROFILES.values()) & profiles.keys():
        spec = profiles[name]
        config = spec["backend_config"]
        if config.get("type") == "codex_cli":
            if name != "verify":
                raise ValueError(f"El perfil {name} no admite codex_cli")
            logging.warning("codex_cli: el contenido de los fragmentos de verify viaja a un servicio externo")
            result[name] = CodexCLIBackend(spec.get("model", config.get("model", "")),
                                           spec.get("timeout_s", config.get("timeout_s", 300)),
                                           spec.get("context_size", config.get("context_size", 128000)))
        elif config.get("type") == "openai_chat":
            result[name] = OpenAIChatBackend(spec.get("base_url", config.get("base_url", "http://127.0.0.1:8080/v1")),
                                             spec.get("model", config.get("model", "")))
        else:
            raise ValueError(f"Backend no admitido para {name}: {config.get('type')}")
    return result
