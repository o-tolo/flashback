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

    new_questions_per_day: int = Field(default=20, ge=0, le=10000)
    daily_question_budget: int = Field(default=50, ge=1, le=10000)
    daily_review_goal: int = Field(default=20, ge=1, le=10000)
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
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(self.user_timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("USER_TIMEZONE desconocida") from exc
        if not 0 <= self.fsrs_fast_ms <= self.fsrs_slow_ms:
            raise ValueError("se requiere 0 <= FSRS_FAST_MS <= FSRS_SLOW_MS")
        return self

    hash_normalized: bool = False

    priority_manual: int = 10
    priority_judge: int = 5
    priority_bulk: int = 0

    embedding_base_url: str = "http://gpu-pc:11434"
    embedding_model: str = "jina-embeddings-v5-text-small"
    embedding_dim: int = 1024
    embedding_timeout_s: float = 30.0
    max_upload_bytes: int = Field(default=10_000_000, ge=1)
    max_artifact_bytes: int = Field(default=1_000_000, ge=1)
    generation_avoid_recent: int = Field(default=20, ge=0, le=1000)
    generation_avoid_similar: int = Field(default=10, ge=0, le=100)
    generation_background_chars: int = Field(default=1200, ge=0, le=10000)
    embedding_retry_batch: int = Field(default=100, ge=1, le=500)

    @property
    def db_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "bitacora.db")

    @property
    def devices_path(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "devices.conf")

    @property
    def courses_dir(self) -> Path:
        from .services.paths import data_path
        return data_path(self, "courses")


@lru_cache
def get_settings() -> Settings:
    return Settings()
