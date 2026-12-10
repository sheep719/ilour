"""S1.5 acceptance: prepare -> generate -> segment graph runs end to end."""

import pytest

from src.config import Settings
from src.llm.gateway import ChatResult
from src.orchestrator import Orchestrator, split_segments


class FakeGateway:
    def __init__(self, reply: str):
        self.reply = reply
        self.seen_messages = None
        self.last_usage = {"mode": "fake", "total_tokens": 7}

    async def chat(self, messages):
        self.seen_messages = messages
        return ChatResult(content=self.reply, model="fake", mode="fake")


def settings():
    return Settings(sentence_delimiters="$", system_prompt="你是陪伴者")


def test_split_segments():
    segs = split_segments("第一句$第二句$第三句", "$")
    assert [s.as_text() for s in segs] == ["第一句", "第二句", "第三句"]
    assert [s.as_text() for s in split_segments("单句", "$")] == ["单句"]
    assert split_segments("  ", "$") == []


@pytest.mark.asyncio
async def test_graph_prepare_generate_segment():
    fake = FakeGateway("你好呀$今天过得怎么样？")
    orch = Orchestrator(gateway=fake, settings=settings())
    state = await orch.run_turn(
        "嗨",
        session_key="t1::web::c1",
        history=[{"role": "assistant", "content": "上次聊到天气"}],
    )
    # prepare: system + history + user
    assert fake.seen_messages[0]["role"] == "system"
    assert fake.seen_messages[1]["content"] == "上次聊到天气"
    assert fake.seen_messages[-1] == {"role": "user", "content": "嗨"}
    # generate + segment
    assert state["reply"] == "你好呀$今天过得怎么样？"
    assert [s.as_text() for s in state["segments"]] == ["你好呀", "今天过得怎么样？"]
    assert state["usage"]["total_tokens"] == 7
    assert not state.get("error")


@pytest.mark.asyncio
async def test_graph_gateway_exception_becomes_error_state():
    class BrokenGateway:
        last_usage = {}

        async def chat(self, messages):
            raise RuntimeError("boom")

    orch = Orchestrator(gateway=BrokenGateway(), settings=settings())
    state = await orch.run_turn("hi")
    assert state["error"] == "boom"
    assert state["segments"] == []
