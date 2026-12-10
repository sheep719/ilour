"""S2.9 acceptance: all 7 commands render, clean, persist, and route."""

import pytest

from src.content.generator import COMMANDS, ContentGenerator
from src.core.router import CommandRouter, parse_command
from src.storage.repository import SQLiteRepository


class FakeGenerator:
    def __init__(self, response="生成内容\\n第二行"):
        self.response = response
        self.calls = []

    async def generate(self, system, prompt):
        self.calls.append((system, prompt))
        return self.response


def make_gen(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    fake = FakeGenerator()
    return ContentGenerator(fake, repo), fake, repo


@pytest.mark.asyncio
async def test_all_seven_commands(tmp_path):
    gen, fake, repo = make_gen(tmp_path)
    context = {
        "avatar_name": "小雪", "recent": "聊了猫", "mood": "开心",
        "date_cn": "2026-12-10", "time_cn": "15:00", "weekday_cn": "周四",
        "user_name": "朋友", "topic": "周末", "preferences": "咖啡", "budget": "200元",
    }
    for command in COMMANDS:
        result = await gen.generate(command, context, user_id="u1")
        assert result.command == command
        assert "生成内容" in result.text
        assert "\n" in result.text  # escaped \n cleaned to real newline
    assert len(fake.calls) == 7
    assert all("avatar_name" not in p for _, p in fake.calls)  # placeholders substituted
    assert gen.history("default", "u1", "diary")
    repo.close()


@pytest.mark.asyncio
async def test_unknown_command_raises(tmp_path):
    gen, _, repo = make_gen(tmp_path)
    with pytest.raises(ValueError):
        await gen.generate("unknown", {})
    repo.close()


def test_render_placeholder_and_clean():
    assert ContentGenerator.render("你好 {name}，{missing}", {"name": "小明"}) == "你好 小明，"
    assert ContentGenerator.clean("  a\\n\\n\\n b  ") == "a\n\n b"


@pytest.mark.asyncio
async def test_commands_route_through_router(tmp_path):
    gen, _, repo = make_gen(tmp_path)
    router = CommandRouter()

    async def handler(args, ctx):
        command = args[0] if args else "diary"
        return await gen.generate(command, {"avatar_name": "小雪"}, user_id=ctx.user_id)

    for cmd in COMMANDS:
        router.register(cmd, handler)

    from src.core.events import EventContext
    from src.models.message import InboundMessage

    ctx = EventContext(event="command", message=InboundMessage.from_text("/diary"), user_id="route-user")
    parsed = parse_command("/diary")
    result = await router.handle(parsed, ctx)
    assert "生成内容" in result.text
    assert gen.history("default", "route-user", "diary")
    repo.close()


def test_command_list_matches_design():
    assert set(COMMANDS) == {"diary", "state", "letter", "list", "pyq", "gift", "shopping"}
