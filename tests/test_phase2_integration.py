"""S2.10 Phase 2 acceptance: cross-module integration.

Checks: persona switching isolates memory; emotion tracks across turns;
worldbook + memory + content generation cooperate. No real LLM/network.
"""

import pytest

from src.config import Settings
from src.content.generator import COMMANDS, ContentGenerator
from src.core.session import SessionManager
from src.emotion.state import StoredEmotionTracker
from src.memory.l1_l2 import EpisodicLog, WorkingMemory
from src.memory.l3 import SemanticMemory
from src.memory.l4 import SummaryMemory
from src.models.message import Segment
from src.persona.card import PersonaCard, WorldBookEntry
from src.persona.worldbook import WorldBook
from src.storage.repository import SQLiteRepository


class FakeGateway:
    last_usage = {}

    async def chat(self, messages):
        from src.llm.gateway import ChatResult
        return ChatResult(content="摘要输出", model="fake", mode="fake")


class FakeContentGen:
    async def generate(self, system, prompt):
        return "生成：" + prompt[:10]


@pytest.mark.asyncio
async def test_persona_switch_isolates_memory(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    mem = SemanticMemory(repo)

    mem.remember("用户喜欢猫", tenant_id="t1", user_id="u1", persona_id="p1")
    mem.remember("用户讨厌猫", tenant_id="t1", user_id="u1", persona_id="p2")

    facts_p1 = mem.recall("猫", tenant_id="t1", user_id="u1", persona_id="p1")
    facts_p2 = mem.recall("猫", tenant_id="t1", user_id="u1", persona_id="p2")
    assert facts_p1[0]["fact"] == "用户喜欢猫"
    assert facts_p2[0]["fact"] == "用户讨厌猫"

    episodes = EpisodicLog(repo)
    episodes.record("s1", "user", "p1 的内容", tenant_id="t1", user_id="u1", persona_id="p1")
    episodes.record("s2", "user", "p2 的内容", tenant_id="t1", user_id="u1", persona_id="p2")
    assert [e["content"] for e in episodes.by_scope("t1", "u1", "p1")] == ["p1 的内容"]
    repo.close()


@pytest.mark.asyncio
async def test_full_turn_with_persona_worldbook_memory_emotion(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")

    card = PersonaCard(
        id="p1", name="小雪", system_prompt="你是温柔的陪伴者",
        character_book=[WorldBookEntry(keys=["猫"], content="用户对猫很细心。", order=5)],
    )
    book = WorldBook.from_card(card)
    context, _ = book.build_context("我家猫今天很乖", turn_index=0)
    assert "对猫很细心" in context

    mem = SemanticMemory(repo)
    mem.remember("用户养了一只猫", user_id="u1", persona_id="p1", importance=0.9)
    recalled = mem.recall("猫", user_id="u1", persona_id="p1", top_k=2)
    assert recalled

    tracker = StoredEmotionTracker(repo)
    state = tracker.update("default", "u1", "s1", "我今天很开心，猫很可爱")
    assert state.primary == "joy"
    assert tracker.history(session_id="s1")

    wm = WorkingMemory(capacity=4)
    wm.push("s1", "user", "我家猫很乖")
    assert len(wm.get("s1")) == 1

    logger = EpisodicLog(repo)
    logger.record_turn("s1", "我家猫很乖", "它一定很幸福", user_id="u1", persona_id="p1")
    assert len(logger.by_scope("default", "u1", "p1")) == 2
    repo.close()


@pytest.mark.asyncio
async def test_seven_commands_all_produce_content(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    gen = ContentGenerator(FakeContentGen(), repo)
    results = []
    for cmd in COMMANDS:
        result = await gen.generate(cmd, {"avatar_name": "小雪", "topic": "周末"}, user_id="u1")
        results.append(result.text)
    assert all(t.startswith("生成：") for t in results)
    assert len(gen.history("default", "u1")) == 7
    repo.close()


@pytest.mark.asyncio
async def test_session_persists_and_restores_with_memory_layers(tmp_path):
    path = tmp_path / "db.sqlite"

    async def handler(key, text, history):
        return [Segment.text("回复：" + text)]

    repo1 = SQLiteRepository(path)
    sm1 = SessionManager(handler, settings=Settings(queue_timeout=0.01), repository=repo1)
    await sm1.submit("t1::web::u1", "第一句")
    await __import__("asyncio").sleep(0.15)
    await sm1.close()
    repo1.close()

    repo2 = SQLiteRepository(path)
    sm2 = SessionManager(handler, settings=Settings(queue_timeout=0.01), repository=repo2)
    assert sm2.get("t1::web::u1").history[0]["content"] == "第一句"
    assert len(sm2.episodic_log.recent("t1::web::u1")) == 2
    await sm2.close()
    repo2.close()
