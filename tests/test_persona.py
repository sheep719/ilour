"""S2.2 acceptance: PersonaCard + avatar.md and .krp import."""

import pytest

from src.persona.card import PersonaCard, load_persona, save_persona
from src.persona.importer import import_avatar_md, import_krp, import_persona


def test_persona_card_schema_and_round_trip(tmp_path):
    card = PersonaCard(id="p1", name="小陪伴", description="温柔", persona="耐心",
                       example_dialogues=["你好", "在呢"])
    path = save_persona(card, tmp_path / "p1")
    restored = load_persona(tmp_path / "p1")
    assert restored.name == "小陪伴"
    assert restored.example_dialogues == ["你好", "在呢"]
    assert "温柔" in restored.system_text()
    assert path.exists()


def test_import_real_avatar_md():
    sample = (
        "C:/Users/21998/WorkBuddy/2026-12-10-13-33-05/"
        "KouriChat-fork/data/avatars/ATRI/avatar.md"
    )
    card = import_avatar_md(sample)
    assert card.id == "ATRI"
    assert "亚托莉" in card.description
    assert card.example_dialogues  # classic lines captured
    assert "主人" in card.creator_notes


def test_import_synthetic_avatar_md(tmp_path):
    md = tmp_path / "小雪" / "avatar.md"
    md.parent.mkdir()
    md.write_text(
        "【角色背景与定位】\n- 你是小雪，一个爱笑的女孩。\n\n"
        "# 性格\n温柔而活泼。\n\n"
        "# 经典台词\n今天天气真好！\n\n"
        "# 备注\n用中文回答。",
        encoding="utf-8",
    )
    card = import_persona(md)
    assert card.name == "小雪"
    assert "小雪" in card.description
    assert "温柔" in card.persona
    assert card.example_dialogues and "天气" in card.example_dialogues[0]


def test_import_krp(tmp_path):
    krp = tmp_path / "hero.krp"
    (krp / "expressions").mkdir(parents=True)
    (krp / "tools").mkdir()
    (krp / "index.toml").write_text(
        'name = "英雄"\ndescription = "勇敢的伙伴"\ncreator = "tester"\n', encoding="utf-8"
    )
    (krp / "heart.prompt").write_text("你是英雄，总是鼓励用户。", encoding="utf-8")
    (krp / "reason.prompt").write_text("冷静分析问题。", encoding="utf-8")
    (krp / "expressions" / "index.json").write_text('["微笑", "挥手"]', encoding="utf-8")
    (krp / "tools" / "weather.py").write_text("def run(): pass", encoding="utf-8")

    card = import_persona(krp)
    assert card.id == "hero.krp"
    assert card.name == "英雄"
    assert "鼓励" in card.persona
    assert card.expressions == ["微笑", "挥手"]
    assert card.tools == ["weather.py"]
    assert card.source_format == "krp"


def test_import_persona_native_json(tmp_path):
    card = PersonaCard(id="native", name="本地")
    save_persona(card, tmp_path / "native")
    restored = import_persona(tmp_path / "native")
    assert restored.id == "native" and restored.name == "本地"


def test_import_unsupported_raises(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        import_persona(p)
