"""S2.5 acceptance: semantic facts, hybrid recall, conflict supersession."""

from src.memory.l3 import LexicalEmbedding, SemanticMemory
from src.storage.repository import SQLiteRepository


def make_mem(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    return SemanticMemory(repo), repo


def test_remember_and_recall(tmp_path):
    mem, repo = make_mem(tmp_path)
    mem.remember("用户喜欢喝咖啡", user_id="u1", persona_id="p1", kind="preference", importance=0.8)
    mem.remember("用户讨厌下雨天", user_id="u1", persona_id="p1", kind="preference")
    result = mem.recall("咖啡", user_id="u1", persona_id="p1", top_k=2)
    assert result[0]["fact"] == "用户喜欢喝咖啡"
    assert "score" in result[0]
    repo.close()


def test_scope_isolation(tmp_path):
    mem, repo = make_mem(tmp_path)
    mem.remember("爱丽丝养猫", tenant_id="t1", user_id="alice", persona_id="p1")
    mem.remember("鲍勃养狗", tenant_id="t1", user_id="bob", persona_id="p1")
    assert len(mem.recall("宠物", tenant_id="t1", user_id="alice", persona_id="p1")) == 1
    assert mem.recall("宠物", tenant_id="t1", user_id="alice", persona_id="p1")[0]["fact"] == "爱丽丝养猫"
    assert mem.recall("宠物", tenant_id="t1", user_id="carol", persona_id="p1") == []
    repo.close()


def test_conflict_supersession(tmp_path):
    mem, repo = make_mem(tmp_path)
    id1 = mem.remember("用户住在北京", user_id="u1", kind="location", confidence=0.9)
    id2 = mem.remember("用户住在上海", user_id="u1", kind="location", confidence=0.9)
    active = repo.get_facts("default", "u1")
    assert len(active) == 1 and active[0]["id"] == id2
    all_facts = repo.get_facts("default", "u1", include_superseded=True)
    assert len(all_facts) == 2
    old = next(f for f in all_facts if f["id"] == id1)
    assert old["superseded_by"] == id2
    repo.close()


def test_lower_confidence_new_fact_dropped(tmp_path):
    mem, repo = make_mem(tmp_path)
    mem.remember("用户在A公司工作", user_id="u1", kind="job", confidence=0.9)
    mem.remember("用户在B公司工作", user_id="u1", kind="job", confidence=0.3)
    active = repo.get_facts("default", "u1")
    assert len(active) == 1 and active[0]["fact"] == "用户在A公司工作"
    repo.close()


def test_forget(tmp_path):
    mem, repo = make_mem(tmp_path)
    fid = mem.remember("临时信息", user_id="u1")
    mem.forget(fid)
    assert mem.recall("临时", user_id="u1") == []
    repo.close()


def test_lexical_embedding_similarity():
    emb = LexicalEmbedding()
    assert emb.similarity("我喜欢咖啡", "咖啡很好喝") > 0
    assert emb.similarity("abc", "xyz") == 0.0
    assert len(emb.embed("hello world")) > 0


def test_hybrid_score_components(tmp_path):
    mem, repo = make_mem(tmp_path)
    repo.add_fact("重要偏好", tenant_id="default", user_id="u1",
                  persona_id="", importance=1.0, kind="preference")
    result = mem.recall("重要", user_id="u1", top_k=1, emotion_hint=1.0)
    assert result[0]["score"] > 0
    repo.close()


def test_context_format(tmp_path):
    mem, repo = make_mem(tmp_path)
    mem.remember("用户喜欢猫", user_id="u1")
    ctx = mem.context("猫", user_id="u1")
    assert "关于用户的记忆" in ctx and "喜欢猫" in ctx
    repo.close()
