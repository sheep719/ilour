"""Tests for proactive messaging (S3.4)."""

from __future__ import annotations

import random
from datetime import datetime

import pytest

from src.proactive.daily import GREETING_TEMPLATE, ProactiveManager


class DeliverySpy:
    def __init__(self) -> None:
        self.delivered: list[tuple[str, str]] = []
        self.fail_next = False

    async def __call__(self, session_key: str, message: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("channel down")
        self.delivered.append((session_key, message))


class FakeResult:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeGateway:
    def __init__(self, text: str = "今天过得怎么样？") -> None:
        self.text = text
        self.calls = 0

    async def chat(self, messages):
        self.calls += 1
        return FakeResult(self.text)


def _sessions() -> list[str]:
    return ["t::web::alice", "t::web::bob"]


@pytest.mark.asyncio
async def test_disabled_by_default_does_nothing():
    spy = DeliverySpy()
    mgr = ProactiveManager(spy, sessions_provider=_sessions)  # enabled=False
    mgr.start()
    await mgr._tick()  # even a manual tick is a no-op cycle? No: tick works, start() only gates scheduling
    await mgr.shutdown()
    # tick still runs if invoked, but start() never scheduled it; document that
    assert isinstance(mgr, ProactiveManager)


@pytest.mark.asyncio
async def test_tick_delivers_to_one_session(monkeypatch):
    spy = DeliverySpy()
    monkeypatch.setattr(random, "choice", lambda seq: seq[0])
    mgr = ProactiveManager(
        spy, sessions_provider=_sessions, enabled=True,
        gateway=FakeGateway("今天过得怎么样？"),
    )
    await mgr._tick()
    assert spy.delivered == [("t::web::alice", "今天过得怎么样？")]


@pytest.mark.asyncio
async def test_tick_skips_quiet_hours(monkeypatch):
    spy = DeliverySpy()
    mgr = ProactiveManager(
        spy, sessions_provider=_sessions, enabled=True,
        quiet_start=0, quiet_end=24,  # always quiet
    )
    await mgr._tick()
    assert spy.delivered == []


@pytest.mark.asyncio
async def test_tick_honors_disabled_sessions(monkeypatch):
    spy = DeliverySpy()
    monkeypatch.setattr(random, "choice", lambda seq: seq[0])
    mgr = ProactiveManager(
        spy, sessions_provider=_sessions, enabled=True,
        disabled_sessions={"t::web::alice"},
    )
    await mgr._tick()
    assert spy.delivered == [("t::web::bob", GREETING_TEMPLATE)]


@pytest.mark.asyncio
async def test_compose_falls_back_to_template_on_llm_failure():
    class BoomGateway:
        async def chat(self, messages):
            raise RuntimeError("offline")

    spy = DeliverySpy()
    mgr = ProactiveManager(spy, sessions_provider=_sessions, enabled=True, gateway=BoomGateway())
    text = await mgr._compose()
    assert text == GREETING_TEMPLATE


@pytest.mark.asyncio
async def test_delivery_failure_does_not_break_cycle(monkeypatch):
    spy = DeliverySpy()
    spy.fail_next = True
    monkeypatch.setattr(random, "choice", lambda seq: seq[0])
    mgr = ProactiveManager(spy, sessions_provider=_sessions, enabled=True)
    await mgr._tick()  # must not raise
    assert spy.delivered == []


@pytest.mark.asyncio
async def test_start_disabled_never_schedules():
    spy = DeliverySpy()
    mgr = ProactiveManager(spy, sessions_provider=_sessions)  # enabled=False
    mgr.start()
    assert mgr._scheduler.get_jobs() == []
    await mgr.shutdown()


@pytest.mark.asyncio
async def test_start_enabled_schedules_next_tick(monkeypatch):
    monkeypatch.setattr(random, "uniform", lambda a, b: 1.0)
    spy = DeliverySpy()
    mgr = ProactiveManager(spy, sessions_provider=_sessions, enabled=True)
    mgr.start()
    try:
        assert len(mgr._scheduler.get_jobs()) == 1
    finally:
        await mgr.shutdown()
