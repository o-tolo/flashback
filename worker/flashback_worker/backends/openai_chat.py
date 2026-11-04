"""Cliente de streaming compatible con llama-server y OpenAI."""
import asyncio
import json
import time

import httpx

from .base import Cancelled, ChatResult, LLMBackend


class OpenAIChatBackend(LLMBackend):
    def __init__(self, base_url, model="", client=None, async_client=None):
        self.base_url = base_url.rstrip("/")
        self.root_url = self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url
        self.api_url = self.base_url if self.base_url.endswith("/v1") else self.base_url + "/v1"
        self.model = model
        self.async_client = async_client
        self.client = client or httpx.Client(timeout=httpx.Timeout(30.0, read=None))

    def health(self):
        try:
            return self.client.get(self.root_url + "/health").is_success
        except httpx.HTTPError:
            return False

    def count_tokens(self, text):
        try:
            response = self.client.post(self.root_url + "/tokenize", json={"content": text})
            response.raise_for_status()
            tokens = response.json()["tokens"]
            return len(tokens) if isinstance(tokens, list) else int(tokens)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None

    def context_size(self):
        response = self.client.get(self.root_url + "/props")
        response.raise_for_status()
        data = response.json()
        value = data.get("default_generation_settings", {}).get("n_ctx") or data.get("n_ctx") or data.get("context_size")
        if not value or int(value) <= 0:
            raise ValueError("El servidor no informa del tamaño de contexto en /props")
        return int(value)

    def chat(self, messages, schema, params, enable_thinking, on_progress, should_cancel):
        params = dict(params)
        for key in ("max_tokens", "max_completion_tokens"):
            if key in params:
                raise ValueError(f"{key} no está permitido")
        payload = {**params, "model": self.model, "messages": messages, "stream": True,
                   "response_format": {"type": "json_schema", "json_schema": {"name": "output", "strict": True, "schema": schema}},
                   "chat_template_kwargs": {"enable_thinking": enable_thinking},
                   "stream_options": {"include_usage": True}}
        if should_cancel():
            raise Cancelled()
        async def generate(client):
            start = time.monotonic()
            text, reasoning, finish, usage = [], [], None, {}
            async with client.stream("POST", self.api_url + "/chat/completions", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    event = json.loads(data)
                    usage = event.get("usage") or usage
                    for choice in event.get("choices", []):
                        delta = choice.get("delta") or {}
                        text.append(delta.get("content") or "")
                        reasoning.append(delta.get("reasoning_content") or "")
                        finish = choice.get("finish_reason") or finish
                    count = usage.get("completion_tokens") or max(0, (sum(map(len, text)) + sum(map(len, reasoning))) // 4)
                    on_progress(count, count / max(time.monotonic() - start, 0.001))
            return ChatResult("".join(text), finish, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

        async def execute(client):
            task = asyncio.create_task(generate(client))
            try:
                while not task.done():
                    if should_cancel():
                        task.cancel()
                        try:
                            await task
                        except asyncio.CancelledError:
                            pass
                        raise Cancelled()
                    await asyncio.wait({task}, timeout=0.1)
                if should_cancel():
                    raise Cancelled()
                return await task
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

        async def run():
            if self.async_client is not None:
                return await execute(self.async_client)
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None)) as client:
                return await execute(client)

        return asyncio.run(run())
