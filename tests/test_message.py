"""S1.2 acceptance: Segment / InboundMessage / OutboundMessage unit tests."""

from src.models.message import InboundMessage, OutboundMessage, Segment


def test_segment_text_factory_and_as_text():
    seg = Segment.text("你好")
    assert seg.type == "text"
    assert seg.data["text"] == "你好"
    assert seg.as_text() == "你好"


def test_segment_all_types_as_text():
    assert Segment.image("http://x/a.png").as_text() == "[图片]"
    assert Segment.audio("http://x/a.mp3").as_text() == "[语音]"
    assert Segment.at("小明", "u1").as_text() == "@小明"
    assert Segment(type="face", data={"name": "微笑"}).as_text() == "[表情:微笑]"
    assert Segment(type="reply", data={}).as_text() == ""
    assert Segment(type="file", data={"name": "a.txt"}).as_text() == "[文件:a.txt]"


def test_inbound_from_text_and_text_property():
    msg = InboundMessage.from_text("  在吗  ", channel="cli", chat_id="c1", tenant_id="t1")
    assert msg.channel == "cli"
    assert msg.chat_id == "c1"
    assert msg.tenant_id == "t1"
    assert msg.text == "在吗"
    assert msg.user_id == msg.sender
    assert msg.msg_id  # generated


def test_inbound_mixed_segments():
    msg = InboundMessage(
        segments=[Segment.text("Hi "), Segment.at("小明"), Segment.text(" 看这个文件")],
    )
    assert msg.text == "Hi @小明 看这个文件"


def test_outbound_from_text_and_session_key():
    out = OutboundMessage.from_text("我在", session_key="t1::web::c1")
    assert out.text == "我在"
    assert out.session_key == "t1::web::c1"
    assert out.msg_id


def test_model_json_round_trip():
    msg = InboundMessage.from_text("round trip", sender="u9")
    data = msg.model_dump_json()
    restored = InboundMessage.model_validate_json(data)
    assert restored.text == msg.text
    assert restored.sender == "u9"
