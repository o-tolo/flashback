"""Opciones del flujo de la interfaz pendientes de incorporarse al Core."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class UIOptions(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)
    generation_require_confirmation: bool = False
