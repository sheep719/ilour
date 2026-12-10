"""Generic protocol adapter (M01/S3.8).

A self-contained webhook protocol with OneBot-v11-style semantics (event
envelope + message segments). **No vendor SDK and no proprietary IM platform
integration** — anything that can POST JSON and receive JSON can talk to the
bot. This adapter is the only place where protocol-shaped envelopes exist,
and it speaks to open endpoints only.

Inbound  → POST /api/adapter/generic  (shared secret header)
Outbound → POST to the configured callback URL (optional; when unset the
           adapter only logs outbound messages, so the loop keeps working).

Envelope (inbound), OneBot-11-flavoured but simplified::

    {
      "post_type": "message",          // only "message" is handled
      "message_type": "private",       // "private" | "group"
      "chat_id": "room-1",
      "sender": {"id": "u1", "nickname": "阿明"},
      "message": [{"type": "text", "data": {"text": "你好"}}],
      "time": 1765350000
    }

Outbound mirrors the same shape with ``post_type: "message_sent"``.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

import httpx

from src.models.message import InboundMessage, OutboundMessage, Segment

logger = logging.getLogger(__name__)

SECRET_HEADER = "X-Adapter-Token"

InboundHandler = Callable[[InboundMessage], Awaitable[None]]


class GenericProtocolAdapter:
    """Bidirectional JSON-over-HTTP adapter. One instance per process."""

    def __init__(
        self,
        secret: str,
        *,
        outbound_url: str = "",
        outbound_secret: str = "",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.secret = secret
        self.outbound_url = outbound_url
        self.outbound_secret = outbound_secret or secret
        self._client = client
        self._handler: InboundHandler | None = None

    # --- inbound -------------------------------------------------------------
    def on_message(self, handler: InboundHandler) -> None:
        self._handler = handler

    def enabled(self) -> bool:
        return bool(self.secret)

    async def handle_webhook(self, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.enabled():
            return {"status": "disabled"}
        if token != self.secret:
            return {"status": "unauthorized"}
        if payload.get("post_type") != "message":
            return {"status": "ignored"}

        sender = payload.get("sender") or {}
        raw_segments = payload.get("message") or []
        segments: list[Segment] = []
        for seg in raw_segments:
            if isinstance(seg, dict) and seg.get("type"):
                segments.append(Segment(type=str(seg["type"]),
                                        data=seg.get("data") or {}))
            elif isinstance(seg, str):  # convenience: plain string = text
                segments.append(Segment.text(seg))
        message_kwargs: dict[str, Any] = {}
        ts = float(payload.get("time") or 0)
        if ts > 0:
            message_kwargs["timestamp"] = ts
        message = InboundMessage(
            channel="generic",
            chat_type="private" if payload.get("message_type") != "group" else "group",
            chat_id=str(payload.get("chat_id") or sender.get("id") or "default"),
            sender=str(sender.get("id") or "anonymous"),
            sender_name=str(sender.get("nickname") or sender.get("id") or "匿名"),
            segments=segments,
            **message_kwargs,
        )
        if self._handler is None:
            return {"status": "no_handler"}
        await self._handler(message)
        return {"status": "ok"}

    # --- outbound ------------------------------------------------------------
    async def send(self, message: OutboundMessage) -> None:
        chat_type = "group" if "::group::" in message.session_key else "private"
        payload = {
            "post_type": "message_sent",
            "channel": message.channel,
            "message_type": chat_type,
            "chat_id": message.chat_id,
            "message": [{"type": s.type, "data": s.data} for s in message.segments],
            "time": message.timestamp,
        }
        if not self.outbound_url:
            logger.info("[generic-out] %s -> %s", message.chat_id,
                        "".join(s.as_text() for s in message.segments))
            return
        client = self._client or httpx.AsyncClient()
        try:
            resp = await client.post(
                self.outbound_url,
                json=payload,
                headers={SECRET_HEADER: self.outbound_secret},
                timeout=10,
            )
            resp.raise_for_status()
        finally:
            if self._client is None:
                await client.aclose()
