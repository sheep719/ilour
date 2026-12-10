"""M06 LLM Gateway: OpenAI-compatible API and local dual-mode client.

Design constraints (technical design 4.3):
  - One OpenAI-compatible interface for remote providers / vLLM / Ollama.
  - Exponential-backoff retry with a hard cap (never ``while True``).
  - Model fallback, ``<think>`` stripping, streaming, token accounting.
  - On total failure, return a bare-persona fallback reply.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from src.config import Settings, get_settings

THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class ChatResult:
    content: str
    model: str
    mode: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)

    def strip_thinking(self) -> "ChatResult":
        self.content = strip_thinking(self.content)
        return self


def strip_thinking(text: str) -> str:
    """Remove ``<think>...</think>`` blocks and trim."""
    return THINK_RE.sub("", text).strip()


@dataclass
class _Endpoint:
    mode: str
    base: str
    model: str
    api_key: str


class LLMGateway:
    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.AsyncClient | None = None,
        fallback_text: str | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._owns_client = client is None
        self.fallback_text = fallback_text or (
            "抱歉，我这边暂时有点走神，没能及时回应你。稍等一下再和我说话好吗？"
        )
        self.last_usage: dict[str, Any] = {}

    def _endpoints(self) -> list[_Endpoint]:
        s = self.settings
        api = _Endpoint("api", s.llm_api_base.rstrip("/"), s.llm_api_model, s.llm_api_key)
        local = _Endpoint("local", s.llm_local_base.rstrip("/"), s.llm_local_model, "")
        if s.llm_mode == "api":
            return [api]
        if s.llm_mode == "local":
            return [local]
        # auto: prefer remote when a key is configured, else local first; then fall back.
        if api.api_key:
            return [api, local]
        return [local, api]

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.settings.request_timeout)
        return self._client

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> "LLMGateway":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    def _headers(self, ep: _Endpoint) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if ep.api_key:
            headers["Authorization"] = f"Bearer {ep.api_key}"
        return headers

    def _payload(self, messages: list[dict[str, str]], ep: _Endpoint, stream: bool) -> dict[str, Any]:
        return {
            "model": ep.model,
            "messages": messages,
            "temperature": self.settings.llm_temperature,
            "max_tokens": self.settings.llm_max_tokens,
            "stream": stream,
        }

    @staticmethod
    def _record_usage(result: ChatResult, usage: dict[str, Any] | None) -> None:
        if not isinstance(usage, dict):
            return
        result.prompt_tokens = int(usage.get("prompt_tokens") or 0)
        result.completion_tokens = int(usage.get("completion_tokens") or 0)
        result.total_tokens = int(usage.get("total_tokens") or 0)

    async def chat(self, messages: list[dict[str, str]]) -> ChatResult:
        """Non-streaming chat with bounded retry and endpoint fallback."""
        endpoints = self._endpoints()
        errors: list[str] = []
        for ep in endpoints:
            for attempt in range(1, max(1, self.settings.retry_limit) + 1):
                try:
                    client = await self._get_client()
                    resp = await client.post(
                        f"{ep.base}/chat/completions",
                        headers=self._headers(ep),
                        json=self._payload(messages, ep, stream=False),
                    )
                    resp.raise_for_status()
                    body = resp.json()
                    content = body["choices"][0]["message"]["content"] or ""
                    result = ChatResult(
                        content=strip_thinking(str(content)),
                        model=str(body.get("model", ep.model)),
                        mode=ep.mode,
                        raw=body,
                    )
                    self._record_usage(result, body.get("usage"))
                    self.last_usage = {
                        "mode": ep.mode,
                        "model": result.model,
                        "total_tokens": result.total_tokens,
                    }
                    return result
                except (httpx.HTTPError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"{ep.mode}/{ep.model} attempt {attempt}: {exc}")
                    if attempt < max(1, self.settings.retry_limit):
                        await asyncio.sleep(0.5 * (2 ** (attempt - 1)))
            # this endpoint exhausted, try the next one
        return ChatResult(
            content=self.fallback_text,
            model="fallback",
            mode="fallback",
            raw={"errors": errors},
        )

    async def stream_chat(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """Stream chat deltas; falls back to a single fallback chunk on failure."""
        ep = self._endpoints()[0]
        client = await self._get_client()
        try:
            async with client.stream(
                "POST",
                f"{ep.base}/chat/completions",
                headers=self._headers(ep),
                json=self._payload(messages, ep, stream=True),
            ) as resp:
                resp.raise_for_status()
                inside_think = False
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                        delta = chunk["choices"][0]["delta"].get("content") or ""
                    except (json.JSONDecodeError, KeyError, TypeError, IndexError):
                        continue
                    if "<think>" in delta:
                        inside_think = True
                        delta = delta.split("<think>", 1)[0]
                    if inside_think:
                        if "</think>" in delta:
                            inside_think = False
                            delta = delta.split("</think>", 1)[-1]
                        else:
                            continue
                    if delta:
                        yield delta
        except (httpx.HTTPError, OSError) as exc:
            yield self.fallback_text
            self.last_usage = {"mode": "fallback", "error": str(exc)}
