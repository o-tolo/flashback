"""El backend codex exec para verify se implementará en H7."""
from .base import LLMBackend


class CodexCLIBackend(LLMBackend):
    def _unavailable(self):
        raise NotImplementedError("codex_cli está previsto para verify en H7")

    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
        return self._unavailable()

    def health(self):
        return False

    def count_tokens(self, text):
        return self._unavailable()

    def context_size(self):
        return self._unavailable()
