"""Web Chat adapter: WebSocket and REST bridge to the session manager."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.models.message import InboundMessage, OutboundMessage

# A socket sender sends a plain dict payload to one connected client.
SocketSend = Callable[[dict], Awaitable[None]]


class WebAdapter:
    """Holds connected sockets and routes outbound messages to their chat_id."""

    def __init__(self) -> None:
        self._sockets: dict[str, list[WebSocket]] = {}
        # S7.3: bounded msg_id memory per session for inbound idempotency.
        self._seen: dict[str, set[str]] = {}
        self._seen_order: dict[str, list[str]] = {}
        self.seen_capacity = 512

    def is_duplicate(self, session_key: str, msg_id: str) -> bool:
        """Return True if msg_id was already accepted for this session (S7.3).

        Duplicate inbound frames are acknowledged but not submitted again, so a
        reconnect that replays a queued message cannot produce two turns.
        """
        if not msg_id:
            return False
        seen = self._seen.setdefault(session_key, set())
        if msg_id in seen:
            return True
        seen.add(msg_id)
        order = self._seen_order.setdefault(session_key, [])
        order.append(msg_id)
        while len(order) > self.seen_capacity:
            old = order.pop(0)
            seen.discard(old)
        return False

    def reset_seen(self, session_key: str | None = None) -> None:
        if session_key is None:
            self._seen.clear()
            self._seen_order.clear()
        else:
            self._seen.pop(session_key, None)
            self._seen_order.pop(session_key, None)

    async def ack(self, session_key: str, msg_id: str) -> None:
        """Send a delivery receipt to all sockets registered for the session."""
        payload = {"type": "ack", "msg_id": msg_id, "session_key": session_key}
        for ws in list(self._sockets.get(session_key, [])):
            try:
                await ws.send_json(payload)
            except Exception:
                self.unregister(session_key, ws)

    def register(self, chat_id: str, ws: WebSocket) -> None:
        self._sockets.setdefault(chat_id, []).append(ws)

    def unregister(self, chat_id: str, ws: WebSocket) -> None:
        if chat_id in self._sockets and ws in self._sockets[chat_id]:
            self._sockets[chat_id].remove(ws)

    async def send(self, message: OutboundMessage) -> None:
        payload = {
            "msg_id": message.msg_id,
            "session_key": message.session_key,
            "segments": [s.model_dump() for s in message.segments],
            "text": message.text,
            "timestamp": message.timestamp,
        }
        # Sockets are registered under the full session key from the WS query param;
        # fall back to chat_id for bare-chat clients.
        reg_key = message.session_key if self._sockets.get(message.session_key) else message.chat_id
        targets = self._sockets.get(reg_key, [])
        for ws in list(targets):
            try:
                await ws.send_json(payload)
            except Exception:  # connection closed mid-send
                self.unregister(reg_key, ws)

    def to_inbound(self, chat_id: str, text: str, sender: str = "user", tenant_id: str = "default") -> InboundMessage:
        return InboundMessage.from_text(
            text, channel="web", chat_id=chat_id, sender=sender, tenant_id=tenant_id
        )


def build_chat_router(
    submit: Callable[[str, str], Awaitable[None]],
    interject: Callable[[str, str], None],
    adapter: WebAdapter,
) -> APIRouter:
    """Build WebSocket chat routes bound to session manager callbacks."""
    router = APIRouter()

    @router.websocket("/ws/chat")
    async def ws_chat(websocket: WebSocket, session_id: str = "default") -> None:
        await websocket.accept()
        adapter.register(session_id, websocket)
        try:
            while True:
                data = await websocket.receive_json()
                text = str(data.get("text", ""))
                if data.get("type") == "interject":
                    interject(session_id, text)
                    continue
                if data.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                    continue
                msg_id = str(data.get("msg_id", ""))
                # S7.3: ack on receipt; drop replays so reconnects never duplicate.
                if msg_id and adapter.is_duplicate(session_id, msg_id):
                    await adapter.ack(session_id, msg_id)
                    continue
                if msg_id:
                    await adapter.ack(session_id, msg_id)
                if not text:
                    continue
                await submit(session_id, text)
        except WebSocketDisconnect:
            pass
        finally:
            adapter.unregister(session_id, websocket)

    return router
