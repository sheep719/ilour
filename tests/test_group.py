"""Tests for group chat coordination (S3.6)."""

from __future__ import annotations

import asyncio

import pytest

from src.group.coordinator import GroupCoordinator
from src.memory.l3 import LexicalEmbedding, SemanticMemory
from src.memory.l4 import SummaryMemory
from src.models.message import InboundMessage, Segment
from src.storage.repository import SQLiteRepository


@pytest.fixture()
def coord():
    return GroupCoordinator(bot_names=["小艾"], personas=["小艾", "阿澈"])


# --- trigger rules -------------------------------------------------------------
def _msg(text: str) -> InboundMessage:
    return InboundMessage.from_text(text, channel="web", chat_type="group", chat_id="g1")


def test_respond_on_at_segment(coord):
    m = InboundMessage(
        chat_type="group", chat_id="g1",
        segments=[Segment(type="at", data={"name": "小艾"}), Segment.text("今天吃什么")],
    )
    assert coord.should_respond(m) is True
    assert coord.mentions(m) == ["小艾"]


def test_respond_on_name_mention(coord):
    assert coord.should_respond(_msg("小艾你觉得呢")) is True


def test_respond_on_open_question(coord):
    assert coord.should_respond(_msg("大家晚饭吃什么？")) is True


def test_silent_on_plain_statement(coord):
    assert coord.should_respond(_msg("哈哈哈笑死")) is False


# --- speaker order ---------------------------------------------------------------
def test_mentioned_persona_answers_first(coord):
    order = coord.select_speakers(["阿澈"])
    assert order == ["阿澈", "小艾"]


def test_default_order_preserved(coord):
    assert coord.select_speakers([]) == ["小艾", "阿澈"]


# --- interrupt ---------------------------------------------------------------------
@pytest.mark.asyncio
async def test_newer_message_interrupts_inflight_turn(coord):
    started = asyncio.Event()

    async def composing():
        started.set()
        await asyncio.sleep(5)
        return "done"

    turn = coord.begin_turn("t::group::g1", "小艾")
    turn.task = asyncio.ensure_future(composing())
    await started.wait()

    newer = coord.begin_turn("t::group::g1", "阿澈")  # interrupts the first
    # cancellation is pending (Task.cancelling() >= 1 on 3.11+) or already done
    cancelling = getattr(turn.task, "cancelling", lambda: 0)()
    assert turn.task.cancelled() or turn.task.done() or cancelling > 0
    coord.end_turn(newer)
    with pytest.raises(asyncio.CancelledError):
        await turn.task


# --- isolation: group memory never leaks to private -----------------------------------
class FakeSummarizer:
    async def summarize(self, text: str) -> str:
        return f"摘要：{text[:50]}"


@pytest.mark.asyncio
async def test_group_and_private_memory_isolated(tmp_path):
    """@ 与私聊的记忆互不污染：群会话用独立的伪 user_id 隔离。"""
    repo = SQLiteRepository(str(tmp_path / "iso.db"))
    memory = SemanticMemory(repo, embedder=LexicalEmbedding())
    summary = SummaryMemory(repo, summarizer=FakeSummarizer())

    private_uid = "alice"
    group_uid = GroupCoordinator.group_session_key("t", "g1")  # t::group::g1

    memory.remember("用户对芒果过敏", tenant_id="t", user_id=private_uid)
    await summary.write_diary(tenant_id="t", user_id=group_uid,
                              mood="开心", note="群友讨论了晚饭")

    # private fact stays private
    assert any("芒果" in f["fact"]
               for f in memory.recall("芒果", tenant_id="t", user_id=private_uid))
    assert memory.recall("芒果", tenant_id="t", user_id=group_uid) == []

    # group diary stays in the group
    assert any("晚饭" in d for d in summary.get_diary(tenant_id="t", user_id=group_uid))
    assert summary.get_diary(tenant_id="t", user_id=private_uid) == []
    repo.close()
