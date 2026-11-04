"""Contrato de los adaptadores de modelos."""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class ChatResult:
    text: str
    finish_reason: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0


class Cancelled(Exception):
    pass


class LLMBackend(ABC):
    @abstractmethod
    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel) -> ChatResult: ...

    @abstractmethod
    def health(self) -> bool: ...

    @abstractmethod
    def count_tokens(self, text: str) -> int | None: ...

    @abstractmethod
    def context_size(self) -> int: ...
