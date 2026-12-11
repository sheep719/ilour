"""Phase 2 wiring: persona/worldbook/memory reach the LLM system prompt."""

import pytest

from src.config import Settings
from src.context import ContextAssembler
from src.llm.gateway import ChatResult
from src.memory.l3 import SemanticMemory
from src.orchestrator import Orchestrator
from src.persona.card import PersonaCard, WorldBookEntry
from src.storage.repository import SQLiteRepository


class CapturingGateway:
    last_usage = {}

    def __init__(self):
        self.messages = None

    async def chat(self, messages):
        self.messages = messages
        return ChatResult(content="收到", model="fake", mode="fake")


@pytest.mark.asyncio
async def test_context_reaches_prompt(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    persona = PersonaCard(
        id="p1", name="小雪", system_prompt="你是温柔的陪伴者",
        example_dialogues=["你好呀"],
        character_book=[WorldBookEntry(keys=["猫"], content="用户很喜欢猫。", order=5)],
    )
    semantic = SemanticMemory(repo)
    semantic.remember("用户对猫过敏", user_id="u1", persona_id="p1", importance=0.9)

    assembler = ContextAssembler(persona=persona, semantic=semantic)
    gw = CapturingGateway()
    orch = Orchestrator(gateway=gw, settings=Settings(), context_provider=assembler)

    await orch.run_turn("我家猫很乖", session_key="default::web::u1")

    system = gw.messages[0]["content"]
    assert "温柔的陪伴者" in system
    assert "用户很喜欢猫" in system  # worldbook
    assert "用户对猫过敏" in system  # semantic memory
    assert "你好呀" in system  # example dialogue
    repo.close()


@pytest.mark.asyncio
async def test_no_context_provider_keeps_phase1_behavior():
    gw = CapturingGateway()
    orch = Orchestrator(gateway=gw, settings=Settings())
    await orch.run_turn("你好")
    # S6.3 appends a safety boundary after the base persona prompt.
    assert gw.messages[0]["content"].startswith(Settings().system_prompt)
    assert "安全边界" in gw.messages[0]["content"]
