"""Contrato de los adaptadores de modelos."""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class ChatResult:
    text: str
    finish_reason: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0      # parte de tokens_in servida desde la caché del prompt (Codex la informa; mucho más barata)
    tokens_reasoning: int = 0   # parte de tokens_out dedicada a razonar


class Cancelled(Exception):
    pass


class BackendUnavailable(Exception):
    """El backend no puede atender trabajos ahora (p. ej. cuota agotada): el trabajo se devuelve y el Worker espera."""

    def __init__(self, message, retry_after_s):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class LLMBackend(ABC):
    @abstractmethod
    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel) -> ChatResult: ...

    @abstractmethod
    def health(self) -> bool: ...

    @abstractmethod
    def count_tokens(self, text: str) -> int | None: ...

    @abstractmethod
    def context_size(self) -> int: ...
