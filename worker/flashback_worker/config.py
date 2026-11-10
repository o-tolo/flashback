"""Configuración del proceso y carga de perfiles."""
import os
import socket
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class Settings:
    core_url: str = "http://127.0.0.1:8000"
    worker_token: str = ""
    worker_id: str = ""
    profiles_file: str = ""
    llm_base_url: str = "http://127.0.0.1:8080/v1"
    log_level: str = "INFO"
    validation_retries: int = 1
    persist_prompt_text: bool = False
    min_free_tokens: int = 8192

    @classmethod
    def from_env(cls):
        return cls(core_url=os.getenv("CORE_URL", cls.core_url),
                   worker_token=os.getenv("WORKER_TOKEN", ""),
                   worker_id=os.getenv("WORKER_ID", socket.gethostname()),
                   profiles_file=os.getenv("WORKER_PROFILES_FILE", ""),
                   llm_base_url=os.getenv("LLM_BASE_URL", cls.llm_base_url),
                   log_level=os.getenv("WORKER_LOG_LEVEL", "INFO"),
                   validation_retries=int(os.getenv("WORKER_VALIDATION_RETRIES", "1")),
                   persist_prompt_text=os.getenv("PERSIST_PROMPT_TEXT", "false").lower() in ("1", "true", "yes", "on"),
                   min_free_tokens=int(os.getenv("WORKER_MIN_FREE_TOKENS", "8192")))


# Trabajos que un perfil puede ejecutar a la vez (un hilo por plaza).
MAX_CONCURRENCY = 16


def external_allowed(spec, backend) -> bool:
    """Los perfiles generate/build solo usan un servicio externo si se declara de forma explícita."""
    return bool(spec.get("allow_external", backend.get("allow_external", False)))


def load_profiles(settings: Settings) -> dict:
    if settings.validation_retries < 0 or settings.min_free_tokens < 0:
        raise ValueError("Los límites del Worker no pueden ser negativos")
    if settings.profiles_file:
        config = yaml.safe_load(Path(settings.profiles_file).read_text(encoding="utf-8")) or {}
    else:
        config = {"backends": {"local": {"type": "openai_chat", "base_url": settings.llm_base_url}},
                  "profiles": {"generate": {"backend": "local"}, "build": {"backend": "local"}, "verify": {"backend": "local", "params": {"temperature": 0.0}, "enable_thinking": True}}}
    backends = config.get("backends", {})
    profiles = {}
    for name, spec in config.get("profiles", {}).items():
        backend_name = spec.get("backend", "local")
        backend = backends.get(backend_name)
        if backend is None:
            raise ValueError(f"Backend desconocido para {name}: {backend_name}")
        if name in ("generate", "build") and backend.get("type") == "codex_cli" and not external_allowed(spec, backend):
            raise ValueError(f"El perfil {name} no admite codex_cli sin allow_external: true "
                             "(el contenido de los apuntes saldría del equipo)")
        concurrency = spec.get("concurrency", 1)
        if isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= MAX_CONCURRENCY:
            raise ValueError(f"El perfil {name} necesita concurrency entero entre 1 y {MAX_CONCURRENCY}")
        profiles[name] = {**spec, "backend_name": backend_name, "backend_config": backend}
    return profiles
