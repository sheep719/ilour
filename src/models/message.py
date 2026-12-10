"""Unified message and segment model shared by every adapter."""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

SegmentType = Literal["text", "image", "audio", "video", "at", "face", "reply", "file"]


class Segment(BaseModel):
    type: SegmentType = "text"
    data: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def text(cls, value: str) -> "Segment":
        return cls(type="text", data={"text": value})

    def as_text(self) -> str:
        if self.type == "text":
            return str(self.data.get("text", ""))
        if self.type == "at":
            return f"@{self.data.get('name', '')}"
        if self.type == "image":
            return "[图片]"
        if self.type == "audio":
            return "[语音]"
        return ""


class InboundMessage(BaseModel):
    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    channel: str = "web"
    chat_type: Literal["private", "group"] = "private"
    chat_id: str = "default"
    sender: str = "user"
    sender_name: str = "用户"
    segments: list[Segment] = Field(default_factory=list)
    timestamp: float = Field(default_factory=time.time)

    @property
    def text(self) -> str:
        return "".join(segment.as_text() for segment in self.segments).strip()

    @classmethod
    def from_text(cls, text: str, **kwargs: Any) -> "InboundMessage":
        return cls(segments=[Segment.text(text)], **kwargs)


class OutboundMessage(BaseModel):
    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    session_key: str = ""
    channel: str = "web"
    chat_id: str = "default"
    segments: list[Segment] = Field(default_factory=list)
    timestamp: float = Field(default_factory=time.time)

    @property
    def text(self) -> str:
        return "".join(segment.as_text() for segment in self.segments)
