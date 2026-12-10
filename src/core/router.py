"""M03 command router: parse and dispatch ``/`` commands.

Rules:
  - Only text starting with ``/`` is treated as a command.
  - First token is the command name (case-insensitive), rest are arguments.
  - Unknown commands return a marker so the caller can send help text.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from src.core.events import COMMAND_RECEIVE, EventContext
from src.models.message import InboundMessage

CommandHandler = Callable[[list[str], EventContext], Any | Awaitable[Any]]


@dataclass
class ParsedCommand:
    name: str
    args: list[str]
    raw: str

    @property
    def arg_text(self) -> str:
        return " ".join(self.args)


def parse_command(text: str, prefixes: tuple[str, ...] = ("/",)) -> ParsedCommand | None:
    """Parse a command line. Returns None when text is not a command."""
    stripped = text.strip()
    if not stripped:
        return None
    prefix = next((p for p in prefixes if stripped.startswith(p)), None)
    if prefix is None or len(stripped) == len(prefix):
        return None
    parts = stripped[len(prefix) :].split()
    if not parts:
        return None
    return ParsedCommand(name=parts[0].lower(), args=parts[1:], raw=stripped)


class CommandRouter:
    def __init__(self) -> None:
        self._commands: dict[str, CommandHandler] = {}

    def register(self, name: str, handler: CommandHandler) -> None:
        self._commands[name.lower()] = handler

    def unregister(self, name: str) -> None:
        self._commands.pop(name.lower(), None)

    async def handle(self, parsed: ParsedCommand, ctx: EventContext) -> Any:
        """Call the registered handler, or return None for unknown commands."""
        handler = self._commands.get(parsed.name)
        if handler is None:
            return None
        result = handler(parsed.args, ctx)
        if inspect.isawaitable(result):
            return await result
        return result

    async def dispatch_text(self, text: str, ctx: EventContext) -> Any:
        """Convenience: parse then handle in one call."""
        parsed = parse_command(text)
        if parsed is None:
            return None
        return await self.handle(parsed, ctx)


async def route_inbound(
    dispatcher: Any, router: CommandRouter, ctx: EventContext
) -> bool:
    """Pipeline helper: relay COMMAND_RECEIVE when inbound text is a command.

    Returns True if the message was a command (and context was stopped),
    False otherwise so the caller can continue with normal chat flow.
    """
    parsed = parse_command(ctx.message.text)
    if parsed is None:
        return False
    ctx.payload["command"] = parsed
    await router.handle(parsed, ctx)
    ctx.stopped = True
    return True
