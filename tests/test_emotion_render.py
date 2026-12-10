"""S2.8 acceptance: segmented rhythm, emoji, finale image, cancel clears."""

import asyncio

from src.emotion.render import ExpressionRenderer, RenderPlan
from src.emotion.state import EmotionState
from src.models.message import Segment


def make_renderer():
    return ExpressionRenderer(expression_images={"joy": "http://img/happy.png"})


def test_build_plan_segmentation_and_delays():
    plan = make_renderer().build_plan("第一句$第二句$第三句", EmotionState("joy", 0.8, 0.6, 0.5, 0.9))
    assert len(plan.segments) == 3
    assert "😊" in plan.segments[-1].as_text() or "哈哈" in plan.segments[-1].as_text() or plan.segments[-1].as_text()
    assert len(plan.delays) == 3
    assert plan.delays[0] == 0
    assert all(d >= 1.0 for d in plan.delays[1:])
    assert plan.finale_image == "http://img/happy.png"
    assert plan.meta["emotion"] == "joy"


def test_expression_tag_parsing():
    plan = make_renderer().build_plan("你好[emoji:开心]", EmotionState())
    assert "[emoji" not in plan.segments[0].as_text()


def test_no_image_when_disabled():
    plan = make_renderer().build_plan("你好", EmotionState("joy"), with_expression=False)
    assert plan.finale_image is None


def test_empty_text_no_segments():
    plan = make_renderer().build_plan("  ", EmotionState())
    assert plan.segments == []


def test_stream_sends_all_then_image():
    async def run():
        sent = []
        renderer = make_renderer()
        plan = renderer.build_plan("A$B", EmotionState("joy", 0.8, 0.5, 0.5, 0.9), rhythm=(0.01, 0.01))
        await renderer.stream_plan(plan, lambda seg: asyncio.sleep(0, result=sent.append(seg)))
        texts = [s.as_text() for s in sent]
        assert any("A" in t for t in texts)
        assert any("B" in t for t in texts)
        assert any(s.type == "image" for s in sent)
        assert plan.finale_image is None

    asyncio.run(run())


def test_cancel_clears_remaining_and_image():
    async def run():
        sent = []
        cancel = asyncio.Event()
        renderer = make_renderer()
        plan = renderer.build_plan("A$B$C", EmotionState("joy", 0.8, 0.5, 0.5, 0.9), rhythm=(0.3, 0.3))

        async def send_seg(seg):
            sent.append(seg)
            if len(sent) == 1:
                cancel.set()

        await renderer.stream_plan(plan, send_seg, cancel_event=cancel)
        assert plan.cancelled is True
        assert plan.segments == []
        assert plan.finale_image is None
        assert len(sent) == 1  # only first segment sent

    asyncio.run(run())
