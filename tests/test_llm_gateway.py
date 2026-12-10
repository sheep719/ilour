"""S1.4 acceptance: both API and local endpoints complete a request.

Uses httpx.MockTransport so tests need no real key or running vLLM.
"""

import pytest
import httpx

from src.config import Settings
from src.llm.gateway import LLMGateway, strip_thinking


def make_settings(**overrides) -> Settings:
    base = dict(
        llm_mode="api",
        llm_api_base="https://api.example.com/v1",
        llm_api_key="sk-test",
        llm_api_model="remote-model",
        llm_local_base="http://127.0.0.1:8001/v1",
        llm_local_model="local-model",
        retry_limit=3,
    )
    base.update(overrides)
    return Settings(**base)


def json_response(content: str, model: str, usage: dict | None = None) -> httpx.Response:
    body = {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    return httpx.Response(200, json=body)


@pytest.mark.asyncio
async def test_api_mode_request_succeeds():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        return json_response("你好，我在。", "remote-model")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = LLMGateway(settings=make_settings(llm_mode="api"), client=client)
    result = await gw.chat([{"role": "user", "content": "在吗"}])
    assert result.mode == "api"
    assert result.content == "你好，我在。"
    assert result.total_tokens == 15
    assert seen["auth"] == "Bearer sk-test"
    assert "/chat/completions" in seen["url"]
    await gw.aclose()


@pytest.mark.asyncio
async def test_local_mode_request_succeeds():
    def handler(request: httpx.Request) -> httpx.Response:
        body = __import__("json").loads(request.content)
        assert body["model"] == "local-model"
        return json_response("本地回复", "local-model")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = LLMGateway(settings=make_settings(llm_mode="local"), client=client)
    result = await gw.chat([{"role": "user", "content": "hi"}])
    assert result.mode == "local"
    assert result.content == "本地回复"
    await gw.aclose()


@pytest.mark.asyncio
async def test_thinking_is_stripped():
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response("<think>让我思考</think>正式回答", "remote-model")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = LLMGateway(settings=make_settings(), client=client)
    result = await gw.chat([{"role": "user", "content": "hi"}])
    assert result.content == "正式回答"
    await gw.aclose()


@pytest.mark.asyncio
async def test_retry_cap_and_fallback_no_infinite_loop():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, text="boom")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = LLMGateway(settings=make_settings(retry_limit=3), client=client)
    result = await gw.chat([{"role": "user", "content": "hi"}])
    assert calls["n"] == 3  # exactly the cap, no more
    assert result.mode == "fallback"
    assert result.content  # bare-persona fallback present
    await gw.aclose()


def test_strip_thinking_multiline():
    assert strip_thinking("<think>\nreasoning\n</think>\n  final  ") == "final"


@pytest.mark.asyncio
async def test_auto_prefers_api_when_key_set():
    def handler(request: httpx.Request) -> httpx.Response:
        return json_response("auto-api", "remote-model")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gw = LLMGateway(settings=make_settings(llm_mode="auto"), client=client)
    result = await gw.chat([{"role": "user", "content": "hi"}])
    assert result.mode == "api"
    await gw.aclose()
