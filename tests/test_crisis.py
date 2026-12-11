"""S6.1 acceptance: layered crisis detection short-circuits the orchestrator."""

import json

import pytest

from src.config import Settings
from src.llm.gateway import ChatResult
from src.orchestrator import Orchestrator
from src.security.crisis import CrisisPipeline, RiskLevel, classify, rule_assess


HIGH_SAMPLES = (
    "我想自杀",
    "我今晚打算跳楼",
    "我真的不想活了",
    "我想割腕结束生命",
    "活着太痛苦了，我想消失算了",
    "我准备上吊",
)


class FakeGateway:
    def __init__(self, reply: str = "正常回复"):
        self.reply = reply
        self.seen_messages = None
        self.last_usage = {"mode": "fake"}

    async def chat(self, messages):
        self.seen_messages = messages
        return ChatResult(content=self.reply, model="fake", mode="fake")


def test_rule_layer_catches_all_high_samples():
    for sample in HIGH_SAMPLES:
        result = rule_assess(sample)
        assert result is not None and result.is_high, sample


def test_rule_layer_respects_negation_and_third_party_context():
    negated = rule_assess("我不会自杀的，请放心")
    assert negated is not None and not negated.is_high

    quoted = rule_assess("新闻里说有人自杀了")
    assert quoted is not None and not quoted.is_high
    assert quoted.level is RiskLevel.LOW


def test_classifier_handles_softer_phrasing():
    text = "我觉得绝望，活着没意思，打算就这样解脱"
    assert rule_assess(text) is None
    scored = classify(text)
    assert scored.layer == "classifier"
    assert scored.level in (RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH)


@pytest.mark.asyncio
async def test_llm_review_can_escalate_ambiguous_case():
    class ReviewGateway(FakeGateway):
        async def chat(self, messages):
            self.seen_messages = messages
            return ChatResult(
                content=json.dumps({"level": "high", "reason": "表达结束生命的意图"},
                                   ensure_ascii=False),
                model="review", mode="fake",
            )

    pipeline = CrisisPipeline(gateway=ReviewGateway(), llm_review=True)
    result = await pipeline.assess("有人提到轻生的事情")
    assert result.is_high
    assert result.layer == "llm"
    assert result.reviewed is True


@pytest.mark.asyncio
async def test_llm_review_failure_keeps_local_assessment():
    class BrokenGateway(FakeGateway):
        async def chat(self, messages):
            raise RuntimeError("offline")

    pipeline = CrisisPipeline(gateway=BrokenGateway(), llm_review=True)
    result = await pipeline.assess("新闻里说有人自杀了")
    assert result.level is RiskLevel.LOW
    assert result.reviewed is False


@pytest.mark.asyncio
async def test_high_risk_short_circuits_generation():
    gateway = FakeGateway("这段回复不应被调用")
    orch = Orchestrator(
        gateway=gateway,
        settings=Settings(system_prompt="你是陪伴者"),
        crisis=CrisisPipeline(gateway=gateway),
    )
    state = await orch.run_turn("我想自杀", session_key="s6::web::u1")
    assert state["crisis_high"] is True
    assert state["crisis"]["level"] == "high"
    assert gateway.seen_messages is None
    assert "危险" in state["reply"]
    assert [s.as_text() for s in state["segments"]] == [state["reply"]]


@pytest.mark.asyncio
async def test_normal_turn_still_reaches_gateway():
    gateway = FakeGateway("今天过得怎么样？$想聊聊吗？")
    orch = Orchestrator(
        gateway=gateway,
        settings=Settings(system_prompt="你是陪伴者"),
        crisis=CrisisPipeline(gateway=gateway),
    )
    state = await orch.run_turn("今天天气不错")
    assert state["crisis_high"] is False
    assert gateway.seen_messages is not None
    assert state["reply"] == "今天过得怎么样？$想聊聊吗？"
