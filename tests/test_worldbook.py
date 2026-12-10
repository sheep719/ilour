"""S2.3 acceptance: keyword trigger, order, token budget, sticky, cooldown."""

from src.persona.card import PersonaCard, WorldBookEntry
from src.persona.worldbook import BookState, WorldBook, _approx_tokens


def make_book():
    return WorldBook([
        WorldBookEntry(keys=["猫", "猫咪"], content="用户喜欢猫。", order=1),
        WorldBookEntry(keys=["编程", "代码"], content="用户在学编程，偏好 Python。", order=10),
        WorldBookEntry(keys=["生日"], content="用户生日是 5 月 20 日。", order=5, sticky=2, cooldown=3),
    ])


def test_keyword_trigger_and_order():
    book = make_book()
    result = book.trigger("我家的猫和代码", turn_index=0)
    assert [t.entry.order for t in result] == [10, 1]
    assert result[0].matched_key == "代码"


def test_no_trigger_returns_empty():
    book = make_book()
    assert book.trigger("今天天气不错", turn_index=0) == []


def test_scan_depth_from_history():
    book = WorldBook([WorldBookEntry(keys=["秘密"], content="秘密内容", scan_depth=2)])
    history = [
        {"role": "user", "content": "很早以前提到秘密"},
        {"role": "assistant", "content": "嗯"},
        {"role": "user", "content": "最近的事"},
    ]
    # scan_depth=2 means only last 2 messages scanned; secret is in the 3rd-from-last
    assert book.trigger("最近的事", history, turn_index=0) == []
    book2 = WorldBook([WorldBookEntry(keys=["秘密"], content="秘密内容", scan_depth=3)])
    assert book2.trigger("最近的事", history, turn_index=0)


def test_token_budget_skips_oversized():
    book = WorldBook([
        WorldBookEntry(keys=["a"], content="短", order=2),
        WorldBookEntry(keys=["b"], content="这是一段很长的世界书内容用于测试预算截断机制", order=1),
    ])
    context, _ = book.build_context("a b", token_budget=8)
    assert "短" in context
    assert "很长" not in context


def test_sticky_keeps_entry_active():
    book = make_book()
    state = BookState()
    ctx1, state = book.build_context("我生日快到了", turn_index=0, state=state)
    assert "5 月 20 日" in ctx1
    # no keyword at turn 1, but sticky=2 keeps it active
    ctx2, state = book.build_context("今天聊点别的", turn_index=1, state=state)
    assert "5 月 20 日" in ctx2
    # turn 3: sticky expired
    ctx3, state = book.build_context("今天聊点别的", turn_index=3, state=state)
    assert "5 月 20 日" not in ctx3


def test_cooldown_blocks_retrigger():
    book = make_book()
    state = BookState()
    _, state = book.build_context("生日", turn_index=0, state=state)
    assert book.trigger("生日", turn_index=1, state=state) == []  # cooldown=3
    assert book.trigger("生日", turn_index=4, state=state)  # cooldown passed


def test_context_format():
    book = make_book()
    ctx, _ = book.build_context("猫", turn_index=0)
    assert ctx.startswith("[世界书]")
    assert "喜欢猫" in ctx


def test_from_card():
    card = PersonaCard(id="p", character_book=[WorldBookEntry(keys=["x"], content="内容")])
    book = WorldBook.from_card(card)
    assert len(book.entries) == 1
