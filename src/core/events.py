"""M03 event bus: constants, event context, and dispatcher.

Message flow (per technical design 4.1):
    emit(MESSAGE_RECEIVE) -> safety hook -> command route
    -> relay(COMMAND_RECEIVE) -> relay(PRIVATE|GROUP) -> session manager

``EventContext.stop()`` truncates propagation. Subscribers can be removed
on unload so reloading never leaves stale handlers behind.
"""

from __future__ import annotations

import asyncio
import inspect
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from src.models.message import InboundMessage

# Event name constants.
MESSAGE_RECEIVE = "message_receive"
COMMAND_RECEIVE = "command_receive"
MESSAGE_PRIVATE = "message_private"
MESSAGE_GROUP = "message_group"
NOTICE_RECEIVE = "notice_receive"
REQUEST_RECEIVE = "request_receive"

Handler = Callable[["EventContext"], Any | Awaitable[Any]]


@dataclass
class EventContext:
    """Carries a message plus tenant/user identity through the pipeline."""

    event: str
    message: InboundMessage
    tenant_id: str = "default"
    user_id: str = "user"
    payload: dict[str, Any] = field(default_factory=dict)
    stopped: bool = False

    @property
    def session_key(self) -> str:
        return f"{self.tenant_id}::{self.message.channel}::{self.message.chat_id}"

    def stop(self) -> None:
        """Prevent this event from reaching later subscribers."""
        self.stopped = True


class Dispatcher:
    """Async-safe publish/subscribe bus with ordered handlers and stop support."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, event: str, handler: Handler) -> Callable[[], None]:
        """Register a handler, returning an unsubscribe callable."""
        self._handlers[event].append(handler)

        def unsubscribe() -> None:
            self._unsubscribe(event, handler)

        return unsubscribe

    def _unsubscribe(self, event: str, handler: Handler) -> None:
        handlers = self._handlers.get(event)
        if handlers and handler in handlers:
            handlers.remove(handler)

    def clear(self, event: str | None = None) -> None:
        """Remove all handlers (for one event or the whole bus)."""
        if event is None:
            self._handlers.clear()
        else:
            self._handlers.pop(event, None)

    async def emit(self, event: str, message: InboundMessage, **kwargs: Any) -> EventContext:
        """Dispatch an event to subscribers in registration order."""
        ctx = EventContext(
            event=event,
            message=message,
            tenant_id=kwargs.pop("tenant_id", message.tenant_id),
            user_id=kwargs.pop("user_id", message.user_id),
            payload=kwargs,
        )
        await self.relay(ctx)
        return ctx

    async def relay(self, ctx: EventContext) -> EventContext:
        """Relay an existing context (reusing stop state and payload) to its event handlers."""
        for handler in list(self._handlers.get(ctx.event, [])):
            if ctx.stopped:
                break
            result = handler(ctx)
            if inspect.isawaitable(result):
                await result
        return ctx
