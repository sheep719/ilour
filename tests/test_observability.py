"""S5.3 acceptance: traces capture prompt/token/latency and export optionally."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult
from src.observability import (
    OTLPExporter,
    StructuredFormatter,
    TraceCollector,
    attach_structured_logging,
    redact,
    trace_id_var,
)
from src.orchestrator import Orchestrator


class FakeGateway:
    last_usage = {"mode": "fake", "model": "fake", "total_tokens": 42}

    async def chat(self, messages):
        return ChatResult(content="你好$今天很好", model="fake", mode="fake",
                          total_tokens=42)


def test_redact_and_structured_formatter():
    assert "[redacted]" in redact("key sk-abcdef123456 tail")
    assert redact("x" * 900).endswith("…") is False  # plain truncation
    attach_structured_logging()
    formatter = StructuredFormatter()
    record = logging.LogRecord("ilour.test", logging.INFO, __file__, 1, "hello", (), None)
    payload = json.loads(formatter.format(record))
    assert payload["message"] == "hello"
    assert "trace_id" in payload


def test_trace_collector_is_bounded():
    collector = TraceCollector(max_traces=3)
    for i in range(5):
        span = collector.start(f"t{i}", "turn")
        collector.finish(span, {"n": i})
    traces = collector.list()
    assert len(traces) == 3
    assert traces[0]["trace_id"] == "t2"
    assert len(collector.get("t4")) == 1


def test_otlp_payload_and_export(tmp_path):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    exporter = OTLPExporter("https://otel.example", '{"Authorization":"Basic x"}', client)
    collector = TraceCollector(exporter=exporter)
    span = collector.start("abc", "turn")
    collector.finish(span, {"tokens": 7})
    assert seen == []
    assert exporter.payload([span])["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "turn"

    import asyncio

    exported = asyncio.run(collector.flush("abc"))
    assert exported is True
    assert seen[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"] == "abc"
    assert exporter.headers["Authorization"] == "Basic x"


@pytest.mark.asyncio
async def test_orchestrator_records_turn_trace():
    collector = TraceCollector()
    orch = Orchestrator(gateway=FakeGateway(), tracer=collector)
    result = await orch.run_turn("今天不错", session_key="default::web::u1")
    traces = collector.list()
    assert result["trace_id"] == traces[0]["trace_id"]
    attrs = traces[0]["attributes"]
    assert attrs["tokens"] == 42
    assert attrs["mode"] == "fake"
    assert attrs["reply_chars"] > 0
    assert attrs["prompt_preview"] == "今天不错"
    assert trace_id_var.get() == ""  # context token restored


def test_trace_api_from_app(tmp_path):
    with TestClient(create_app(Settings(
        data_dir=str(tmp_path), db_path=str(tmp_path / "ilour.db"),
        media_dir=str(tmp_path / "media"),
    ))) as client:
        client.app.state.ec.orchestrator.gateway = FakeGateway()
        resp = client.post("/api/chat/mock", json={"text": "测试追踪"}).json()
        traces = client.get("/api/traces").json()
        assert len(traces) == 1
        assert traces[0]["attributes"]["tokens"] == 42
        detail = client.get(f"/api/traces/{traces[0]['trace_id']}").json()
        assert len(detail) == 1
        assert client.post(f"/api/traces/{traces[0]['trace_id']}/flush").json() == {"exported": False}
        assert resp["segments"]
