"""M16 observability: structured logs, bounded trace ring, optional OTLP export.

Local diagnostics work with zero external services. When an OTLP/HTTP endpoint
is configured, completed traces are exported in the background; export failures
never affect a conversation turn.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections import deque
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="")

_KEY_PATTERN = re.compile(r"(sk-[A-Za-z0-9_-]{6,}|Bearer\s+[A-Za-z0-9._-]{6,})", re.I)


def redact(text: str, limit: int = 400) -> str:
    """Short preview with credential-like tokens removed."""
    safe = _KEY_PATTERN.sub("[redacted]", str(text or ""))
    return safe[:limit]


class StructuredFormatter(logging.Formatter):
    """JSON-line formatter including the active trace id when available."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": trace_id_var.get(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def attach_structured_logging(level: int = logging.INFO) -> None:
    """Add one JSON-line handler to the root logger (idempotent)."""
    root = logging.getLogger()
    handler = next((h for h in root.handlers if getattr(h, "_ilour_json", False)), None)
    if handler is None:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredFormatter())
        setattr(handler, "_ilour_json", True)
        root.addHandler(handler)
    handler.setLevel(level)


@dataclass
class Span:
    trace_id: str
    name: str
    start: float
    duration_ms: float = 0.0
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["start_iso"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.start))
        return data


class OTLPExporter:
    """Small OTLP/HTTP JSON exporter for traces (Langfuse-compatible path)."""

    def __init__(self, endpoint: str, headers_json: str = "",
                 client: httpx.AsyncClient | None = None) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.headers: dict[str, str] = {}
        if headers_json:
            try:
                parsed = json.loads(headers_json)
                if isinstance(parsed, dict):
                    self.headers = {str(k): str(v) for k, v in parsed.items()}
            except ValueError:
                logger.warning("invalid OTLP headers JSON; ignoring")
        self._client = client
        self._owns_client = client is None

    def payload(self, spans: list[Span]) -> dict[str, Any]:
        """OTLP resource-spans shape, kept deliberately minimal."""
        return {
            "resourceSpans": [{
                "scopeSpans": [{
                    "spans": [{
                        "traceId": s.trace_id,
                        "name": s.name,
                        "startTimeUnixNano": str(int(s.start * 1_000_000_000)),
                        "endTimeUnixNano": str(int((s.start + s.duration_ms / 1000) * 1_000_000_000)),
                        "status": {"code": 1 if s.status == "ok" else 2},
                        "attributes": [
                            {"key": k, "value": {"stringValue": redact(str(v), 2000)}}
                            for k, v in s.attributes.items()
                        ],
                    } for s in spans],
                }],
            }],
        }

    async def export(self, spans: list[Span]) -> bool:
        if not self.endpoint or not spans:
            return False
        client = self._client or httpx.AsyncClient(timeout=5.0)
        try:
            resp = await client.post(
                f"{self.endpoint}/v1/traces",
                headers={"Content-Type": "application/json", **self.headers},
                json=self.payload(spans),
            )
            return 200 <= resp.status_code < 300
        except (httpx.HTTPError, OSError) as exc:
            logger.debug("OTLP export skipped: %s", exc)
            return False
        finally:
            if self._owns_client:
                await client.aclose()


class TraceCollector:
    """In-memory trace ring; ``get`` supports the console trace inspector."""

    def __init__(self, max_traces: int = 200,
                 exporter: OTLPExporter | None = None) -> None:
        self._spans: deque[Span] = deque(maxlen=max_traces)
        self.exporter = exporter

    @staticmethod
    def new_trace_id() -> str:
        return uuid.uuid4().hex

    def start(self, trace_id: str, name: str,
              attributes: dict[str, Any] | None = None) -> Span:
        span = Span(trace_id=trace_id, name=name, start=time.time(),
                    attributes=dict(attributes or {}))
        self._spans.append(span)
        return span

    def finish(self, span: Span, attributes: dict[str, Any] | None = None,
               status: str = "ok") -> Span:
        span.duration_ms = max(0.0, (time.time() - span.start) * 1000)
        span.status = status
        span.attributes.update(attributes or {})
        return span

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return [s.to_dict() for s in list(self._spans)[-limit:]]

    def get(self, trace_id: str) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self._spans if s.trace_id == trace_id]

    async def flush(self, trace_id: str) -> bool:
        if self.exporter is None:
            return False
        return await self.exporter.export([s for s in self._spans if s.trace_id == trace_id])
