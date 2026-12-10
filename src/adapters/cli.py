"""CLI adapter: interactive terminal chat against the session manager."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable

from src.models.message import OutboundMessage


class CliAdapter:
    def __init__(
        self,
        submit: Callable[[str, str], Awaitable[None]],
        on_output: Callable[[str], None] | None = None,
        session_key: str = "cli::cli::local",
    ) -> None:
        self.submit = submit
        self.on_output = on_output or (lambda text: print(text, flush=True))
        self.session_key = session_key

    async def handle_output(self, message: OutboundMessage) -> None:
        self.on_output(message.text)

    async def run(self) -> None:
        """Read lines from stdin and submit them. Type /quit to exit."""
        loop = asyncio.get_event_loop()
        print("ilour CLI 已启动。输入消息回车发送，输入 /quit 退出。", flush=True)
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            text = line.rstrip("\n")
            if text.strip() == "/quit":
                break
            if text.strip():
                await self.submit(self.session_key, text)
            await asyncio.sleep(0.05)
