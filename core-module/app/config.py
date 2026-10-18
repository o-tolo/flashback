from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Toda clave tunable vive aquí (tabla 1.7 de la spec). Nada literal en código."""

    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)

    data_dir: Path = Path("./data")

    chunk_min_tokens: int = 150
    chunk_max_tokens: int = 700

    dedup_drop_threshold: float = 0.88
    dedup_judge_threshold: float = 0.78
    judge_qa_sampling: float = 0.25

    lease_minutes: int = 5
    job_max_attempts: int = 3

    new_questions_per_day: int = 20
    session_goal_minutes: int = 20
    user_timezone: str = "Europe/Madrid"

    fsrs_fast_ms: int = 4000
    fsrs_slow_ms: int = 12000

    distractors_stored: int = Field(default=5, ge=1)
    distractors_shown: int = Field(default=3, ge=1)

    @model_validator(mode="after")
    def validate_distractor_limits(self):
        if self.distractors_stored < self.distractors_shown:
            raise ValueError("DISTRACTORS_STORED debe ser >= DISTRACTORS_SHOWN")
        return self

    hash_normalized: bool = False

    priority_manual: int = 10
    priority_judge: int = 5
    priority_bulk: int = 0

    embedding_base_url: str = "http://gpu-pc:11434"
    embedding_model: str = "jina-embeddings-v5-text-small"
    embedding_dim: int = 1024
    embedding_timeout_s: float = 30.0

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bitacora.db"

    @property
    def devices_path(self) -> Path:
        return self.data_dir / "devices.conf"

    @property
    def courses_dir(self) -> Path:
        return self.data_dir / "courses"


@lru_cache
def get_settings() -> Settings:
    return Settings()
