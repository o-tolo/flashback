"""Construcción de backends para los perfiles con manejador."""
import logging

from .backends.codex_cli import CodexCLIBackend
from .backends.openai_chat import OpenAIChatBackend
from .config import external_allowed

JOB_PROFILES = {"generate_questions": "generate", "journal_compact": "build", "verify_questions": "verify", "fix_question": "generate",
                "improve_explanation": "generate",
                "build_inventory": "build", "build_outline": "build", "build_refs": "build",
                "build_section": "build", "build_integrate": "build", "build_fix": "build", "verify_notes": "verify", "verify_flagged": "verify",
                "extract_nodes": "generate", "judge_nodes": "verify", "verify_nodes": "verify", "adopt_stub": "generate",
                "node_question": "generate", "link_parents": "generate"}


def build_backends(profiles):
    result = {}
    for name in set(JOB_PROFILES.values()) & profiles.keys():
        spec = profiles[name]
        config = spec["backend_config"]
        if config.get("type") == "codex_cli":
            if name != "verify" and not external_allowed(spec, config):
                raise ValueError(f"El perfil {name} no admite codex_cli sin allow_external: true")
            logging.warning("codex_cli: el contenido de los apuntes (perfil %s) viaja a un servicio externo", name)
            result[name] = CodexCLIBackend(spec.get("model", config.get("model", "")),
                                           spec.get("timeout_s", config.get("timeout_s", 300)),
                                           spec.get("context_size", config.get("context_size", 128000)),
                                           effort=spec.get("effort", config.get("effort", "")),
                                           executable=spec.get("executable", config.get("executable", "codex")),
                                           transport=spec.get("transport", config.get("transport", "default")),
                                           stream_idle_timeout_s=spec.get("stream_idle_timeout_s",
                                                                          config.get("stream_idle_timeout_s", 60)),
                                           runaway_whitespace=spec.get("runaway_whitespace", config.get("runaway_whitespace", 200)),
                                           runaway_retries=spec.get("runaway_retries", config.get("runaway_retries", 2)),
                                           workdir=spec.get("workdir", config.get("workdir", "")))
        elif config.get("type") == "openai_chat":
            result[name] = OpenAIChatBackend(spec.get("base_url", config.get("base_url", "http://127.0.0.1:8080/v1")),
                                             spec.get("model", config.get("model", "")))
        else:
            raise ValueError(f"Backend no admitido para {name}: {config.get('type')}")
    return result
