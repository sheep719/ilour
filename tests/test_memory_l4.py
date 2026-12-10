"""S2.6 acceptance: threshold compaction + diary, scoped and readable."""

import pytest

from src.memory.l4 import LLMSummarizer, SummaryMemory
from src.storage.repository import SQLiteRepository


class FakeSummarizer:
    def __init__(self):
        self.calls = []

    async def summarize(self, text):
        self.calls.append(text)
        return "摘要:" + text[:12]


def make_mem(tmp_path, threshold=3):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    summ = FakeSummarizer()
    return SummaryMemory(repo, summ, threshold=threshold), repo, summ


@pytest.mark.asyncio
async def test_compaction_below_threshold_does_nothing(tmp_path):
    mem, repo, summ = make_mem(tmp_path, threshold=3)
    for i in range(2):
        repo.append_episode(f"r{i}", "s1", "user", f"内容{i}", tenant_id="t1", user_id="u1")
    result = await mem.maybe_compact("t1", "u1")
    assert result == ""
    assert summ.calls == []
    repo.close()


@pytest.mark.asyncio
async def test_compaction_at_threshold(tmp_path):
    mem, repo, summ = make_mem(tmp_path, threshold=3)
    for i in range(3):
        repo.append_episode(f"r{i}", "s1", "user", f"内容{i}", tenant_id="t1", user_id="u1")
    result = await mem.maybe_compact("t1", "u1")
    assert "摘要:" in result
    assert len(summ.calls) == 1
    assert mem.get_summary("t1", "u1") == result
    assert "长期摘要" in mem.context("t1", "u1")
    repo.close()


@pytest.mark.asyncio
async def test_incremental_compaction(tmp_path):
    mem, repo, summ = make_mem(tmp_path, threshold=3)
    for i in range(3):
        repo.append_episode(f"r{i}", "s1", "user", f"旧{i}", tenant_id="t1", user_id="u1")
    first = await mem.maybe_compact("t1", "u1")
    assert first
    # one new episode: below threshold, no change
    repo.append_episode("r3", "s1", "user", "新内容", tenant_id="t1", user_id="u1")
    again = await mem.maybe_compact("t1", "u1")
    assert again == first
    assert len(summ.calls) == 1
    # add 3 more: compact again, merged
    for i in range(4, 7):
        repo.append_episode(f"r{i}", "s1", "user", f"内容{i}", tenant_id="t1", user_id="u1")
    merged = await mem.maybe_compact("t1", "u1")
    assert merged.startswith(first)
    assert len(summ.calls) == 2
    repo.close()


@pytest.mark.asyncio
async def test_diary_write_and_read(tmp_path):
    mem, repo, summ = make_mem(tmp_path)
    entry = await mem.write_diary("t1", "u1", persona_id="p1", mood="开心", note="聊了猫")
    assert entry
    diary = mem.get_diary("t1", "u1", "p1")
    assert diary == [entry]
    assert mem.get_diary("t1", "u1", "p2") == []
    repo.close()


@pytest.mark.asyncio
async def test_llm_summarizer_uses_gateway():
    class FakeResult:
        content = "  最终摘要  "

    class FakeGateway:
        async def chat(self, messages):
            assert messages[0]["role"] == "system"
            return FakeResult()

    s = LLMSummarizer(FakeGateway())
    assert await s.summarize("对话内容") == "最终摘要"


@pytest.mark.asyncio
async def test_scope_isolation(tmp_path):
    mem, repo, summ = make_mem(tmp_path, threshold=2)
    for i in range(2):
        repo.append_episode(f"a{i}", "s1", "user", "alice", tenant_id="t1", user_id="alice")
    await mem.maybe_compact("t1", "alice")
    assert mem.get_summary("t1", "alice")
    assert mem.get_summary("t1", "bob") == ""
    repo.close()
