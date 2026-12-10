"""S2.7 acceptance: emotion classification, VAD, fusion, persistence."""

import pytest

from src.emotion.state import (
    EmotionState, StoredEmotionTracker, classify_text,
    parse_self_report, vader_normalize,
)
from src.storage.repository import SQLiteRepository


def test_vader_normalize_bounds():
    assert vader_normalize(0) == 0
    assert 0.99 < vader_normalize(1000) <= 1
    assert -1 <= vader_normalize(-1000) < -0.99
    assert vader_normalize(1e12) == 1.0
    assert vader_normalize(-1e12) == -1.0
    assert 0 < vader_normalize(3) < 1


def test_classify_positive_negative_neutral():
    joy = classify_text("今天太开心了，真的很高兴！")
    assert joy.primary == "joy"
    assert joy.valence > 0
    assert joy.confidence > 0

    sad = classify_text("我很难过，想念一个人，感觉孤独")
    assert sad.primary == "sad"
    assert sad.valence < 0

    neutral = classify_text("今天星期几？")
    assert neutral.primary == "neutral"
    assert neutral.confidence == 0


def test_classify_vad_centroids():
    anger = classify_text("我生气了，非常愤怒")
    assert anger.primary == "anger"
    assert anger.arousal > 0.5
    assert anger.valence < 0


def test_parse_self_report():
    state = parse_self_report('好的 {"emotion": "joy", "vad": [0.9, 0.7, 0.6]}')
    assert state is not None
    assert state.primary == "joy"
    assert state.valence == 0.9
    assert parse_self_report("no json") is None
    bad = parse_self_report('{"emotion": "unknown", "vad": [0,0,0]}')
    assert bad is not None and bad.primary == "neutral"


@pytest.mark.asyncio
async def test_tracker_fusion_and_persistence(tmp_path):
    """Fusion with mocked LLM self-report is not async here; verify sync path."""
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    tracker = StoredEmotionTracker(repo)

    report = EmotionState("sad", -0.8, 0.5, 0.3, 0.9)
    state = tracker.update("t1", "u1", "s1", "我有点难过", source="user", self_report=report)
    assert state.primary == "sad"
    assert state.valence < 0

    events = tracker.history(session_id="s1")
    assert len(events) == 1
    assert events[0]["label"] == "sad"
    assert events[0]["vad"]["valence"] < 0
    assert events[0]["tenant_id"] == "t1"


def test_tracker_scope_isolation(tmp_path):
    repo = SQLiteRepository(tmp_path / "db.sqlite")
    tracker = StoredEmotionTracker(repo)
    tracker.update("t1", "alice", "s1", "开心")
    tracker.update("t1", "bob", "s2", "生气")
    assert len(tracker.history(user_id="alice")) == 1
    assert tracker.history(user_id="alice")[0]["label"] == "joy"
    assert tracker.history(user_id="bob")[0]["label"] == "anger"
    repo.close()


def test_emotion_state_to_dict():
    s = EmotionState("joy", 0.5, 0.6, 0.7, 0.8)
    assert s.to_dict()["primary"] == "joy"
    assert s.to_vad()["valence"] == 0.5
