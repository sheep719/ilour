"""S1.3 acceptance: emit/relay/stop and command parsing unit tests."""

import pytest

from src.core.events import (
    COMMAND_RECEIVE,
    MESSAGE_PRIVATE,
    Dispatcher,
    EventContext,
)
from src.core.router import CommandRouter, parse_command, route_inbound
from src.models.message import InboundMessage


@pytest.mark.asyncio
async def test_emit_reaches_subscriber_in_order():
    bus = Dispatcher()
    order: list[str] = []

    async def first(ctx):
        order.append("first")

    def second(ctx):
        order.append("second")

    bus.subscribe(MESSAGE_PRIVATE, first)
    bus.subscribe(MESSAGE_PRIVATE, second)
    await bus.emit(MESSAGE_PRIVATE, InboundMessage.from_text("hello", tenant_id="t1"))
    assert order == ["first", "second"]


@pytest.mark.asyncio
async def test_context_carries_tenant_user_and_session_key():
    bus = Dispatcher()
    seen = {}

    async def capture(ctx):
        seen["tenant"] = ctx.tenant_id
        seen["user"] = ctx.user_id
        seen["key"] = ctx.session_key

    bus.subscribe(MESSAGE_PRIVATE, capture)
    await bus.emit(
        MESSAGE_PRIVATE,
        InboundMessage.from_text("hi", channel="web", chat_id="c9", tenant_id="t7", sender="u3"),
    )
    assert seen["tenant"] == "t7"
    assert seen["user"] == "u3"
    assert seen["key"] == "t7::web::c9"


@pytest.mark.asyncio
async def test_stop_truncates_propagation():
    bus = Dispatcher()
    called = []

    async def stopper(ctx):
        called.append("stopper")
        ctx.stop()

    async def should_not_run(ctx):
        called.append("later")

    bus.subscribe(MESSAGE_PRIVATE, stopper)
    bus.subscribe(MESSAGE_PRIVATE, should_not_run)
    await bus.emit(MESSAGE_PRIVATE, InboundMessage.from_text("x"))
    assert called == ["stopper"]


@pytest.mark.asyncio
async def test_unsubscribe_removes_handler():
    bus = Dispatcher()
    calls = []

    def handler(ctx):
        calls.append(1)

    unsub = bus.subscribe(MESSAGE_PRIVATE, handler)
    await bus.emit(MESSAGE_PRIVATE, InboundMessage.from_text("a"))
    unsub()
    await bus.emit(MESSAGE_PRIVATE, InboundMessage.from_text("b"))
    assert calls == [1]


def test_parse_command_basic():
    parsed = parse_command("  /stop  now ")
    assert parsed is not None
    assert parsed.name == "stop"
    assert parsed.args == ["now"]
    assert parsed.arg_text == "now"


def test_parse_command_rejects_plain_text_and_bare_slash():
    assert parse_command("hello") is None
    assert parse_command("/") is None
    assert parse_command("   ") is None


@pytest.mark.asyncio
async def test_command_router_dispatches_and_returns_none_for_unknown():
    router = CommandRouter()
    got = []

    async def stop(args, ctx):
        got.append(args)
        return "stopped"

    router.register("STOP", stop)
    ctx = EventContext(event=COMMAND_RECEIVE, message=InboundMessage.from_text("/stop all"))

    parsed = parse_command("/stop all")
    result = await router.handle(parsed, ctx)
    assert result == "stopped"
    assert got == [["all"]]
    assert await router.dispatch_text("/unknown", ctx) is None


@pytest.mark.asyncio
async def test_route_inbound_stops_context_on_command():
    bus = Dispatcher()
    router = CommandRouter()
    router.register("stop", lambda args, ctx: "ok")
    ctx = EventContext(event=COMMAND_RECEIVE, message=InboundMessage.from_text("/stop"))
    assert await route_inbound(bus, router, ctx) is True
    assert ctx.stopped is True
    assert ctx.payload["command"].name == "stop"

    ctx2 = EventContext(event=COMMAND_RECEIVE, message=InboundMessage.from_text("聊天"))
    assert await route_inbound(bus, router, ctx2) is False
    assert ctx2.stopped is False
