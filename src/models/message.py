"""Unified message and segment model shared by every adapter (M02)."""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

SegmentType = Literal["text", "image", "audio", "video", "at", "face", "reply", "file"]


class Segment(BaseModel):
    """A single message segment. Adapters convert platform payloads into these."""

    type: SegmentType = "text"
    data: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def text(cls, value: str) -> "Segment":
        return cls(type="text", data={"text": value})

    @classmethod
    def image(cls, url: str) -> "Segment":
        return cls(type="image", data={"url": url})

    @classmethod
    def audio(cls, url: str) -> "Segment":
        return cls(type="audio", data={"url": url})

    @classmethod
    def at(cls, name: str, user_id: str = "") -> "Segment":
        return cls(type="at", data={"name": name, "user_id": user_id})

    def as_text(self) -> str:
        """Best-effort plain-text projection used by prompt assembly and tests."""
        if self.type == "text":
            return str(self.data.get("text", ""))
        if self.type == "at":
            return f"@{self.data.get('name', '')}"
        if self.type == "image":
            return "[图片]"
        if self.type == "audio":
            return "[语音]"
        if self.type == "video":
            return "[视频]"
        if self.type == "face":
            return f"[表情:{self.data.get('name', '')}]"
        if self.type == "reply":
            return ""
        if self.type == "file":
            return f"[文件:{self.data.get('name', '')}]"
        return ""


class InboundMessage(BaseModel):
    """A message coming from an adapter into the event bus."""

    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    tenant_id: str = "default"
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

    @property
    def user_id(self) -> str:
        return self.sender

    @classmethod
    def from_text(cls, text: str, **kwargs: Any) -> "InboundMessage":
        return cls(segments=[Segment.text(text)], **kwargs)


class OutboundMessage(BaseModel):
    """A message produced by the orchestrator and sent through an adapter."""

    msg_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    session_key: str = ""
    tenant_id: str = "default"
    channel: str = "web"
    chat_id: str = "default"
    segments: list[Segment] = Field(default_factory=list)
    timestamp: float = Field(default_factory=time.time)

    @property
    def text(self) -> str:
        return "".join(segment.as_text() for segment in self.segments)

    @classmethod
    def from_text(cls, text: str, **kwargs: Any) -> "OutboundMessage":
        return cls(segments=[Segment.text(text)], **kwargs)
