"""S1.6 acceptance: debounce, /stop, session isolation, interject."""

import asyncio
import pytest

from src.config import Settings
from src.core.session import SessionManager
from src.models.message import OutboundMessage, Segment


def fast_settings():
    return Settings(queue_timeout=0.05, stop_word="/stop")


@pytest.mark.asyncio
async def test_debounce_merges_consecutive_messages():
    merged_calls = []

    async def handler(key, text, history):
        merged_calls.append(text)
        return [Segment.text("收到")]

    sm = SessionManager(handler, settings=fast_settings())
    await sm.submit("k1", "第一句")
    await sm.submit("k1", "第二句")
    await sm.submit("k1", "第三句")
    await asyncio.sleep(0.25)
    assert merged_calls == ["第一句；第二句；第三句"]
    await sm.close()


@pytest.mark.asyncio
async def test_session_isolation():
    seen = []

    async def handler(key, text, history):
        seen.append((key, text, len(history)))
        return [Segment.text("ok")]

    sm = SessionManager(handler, settings=fast_settings())
    await sm.submit("A::web::u1", "给A")
    await sm.submit("B::web::u2", "给B")
    await asyncio.sleep(0.25)
    keys = {s[0] for s in seen}
    assert keys == {"A::web::u1", "B::web::u2"}
    assert all(s[2] == 0 for s in seen)  # each has independent empty history
    await sm.close()


@pytest.mark.asyncio
async def test_history_accumulates_within_session():
    histories = []

    async def handler(key, text, history):
        histories.append(list(history))
        return [Segment.text("回复")]

    sm = SessionManager(handler, settings=fast_settings())
    await sm.submit("k1", "第一轮")
    await asyncio.sleep(0.2)
    await sm.submit("k1", "第二轮")
    await asyncio.sleep(0.2)
    assert len(histories) == 2
    assert histories[0] == []
    assert len(histories[1]) == 2  # user + assistant from first round
    assert histories[1][0]["content"] == "第一轮"
    await sm.close()


@pytest.mark.asyncio
async def test_stop_word_clears_pending_and_prevents_generation():
    called = []

    async def handler(key, text, history):
        called.append(text)
        return [Segment.text("不应触发")]

    sm = SessionManager(handler, settings=fast_settings())
    await sm.submit("k1", "要发送的话")
    await sm.force_stop("k1")  # /stop maps here
    await asyncio.sleep(0.2)
    assert called == []
    assert sm.get("k1").pending == []
    await sm.close()


@pytest.mark.asyncio
async def test_interject_cancels_busy_generation():
    started = asyncio.Event()
    cancelled = []

    async def handler(key, text, history):
        if text == "慢回复":
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.append(text)
                raise
        return [Segment.text(text)]

    sent = []

    async def sender(out: OutboundMessage):
        sent.append(out.text)

    sm = SessionManager(handler, settings=fast_settings())
    sm.add_sender(sender)
    await sm.submit("k1", "慢回复")
    await asyncio.sleep(0.2)  # let worker start
    assert started.is_set()
    sm.interject("k1", "插话")
    await asyncio.sleep(0.4)
    assert "慢回复" in cancelled
    assert "插话" in sent
    await sm.close()


@pytest.mark.asyncio
async def test_submit_stop_word_routes_to_force_stop():
    called = []

    async def handler(key, text, history):
        called.append(text)
        return [Segment.text("x")]

    sm = SessionManager(handler, settings=fast_settings())
    await sm.submit("k1", "hello")
    await sm.submit("k1", "/stop")
    await asyncio.sleep(0.2)
    assert called == []
    await sm.close()
