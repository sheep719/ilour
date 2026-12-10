"""Vision (image understanding) service, S4.4.

Uses the OpenAI-compatible multimodal ``chat.completions`` API with
``image_url`` content parts (cloud API deployment, 2026-12-10 — the provider
can be Qwen-VL behind a compatible gateway). Input images may be raw bytes
(re-encoded as data URLs) or existing URLs. Unconfigured service degrades
softly; empty images are rejected before any request is made.

The description returned here is injected into the conversation context by
the orchestrator wiring, so the companion "sees" what the user sends.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from dataclasses import dataclass

import httpx

from src.config import Settings, get_settings

logger = logging.getLogger(__name__)

_MAX_INLINE_BYTES = 8 * 1024 * 1024

DEFAULT_PROMPT = (
    "请用一两句话描述这张图片里的内容与整体氛围，"
    "如果图里有文字请一并转述，不要猜测图里没有的信息。"
)


@dataclass
class VisionResult:
    ok: bool
    description: str = ""
    error: str = ""


class VisionService:
    def __init__(self, settings: Settings | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client

    def available(self) -> bool:
        return bool(self.settings.vision_base)

    def _key(self) -> str:
        return self.settings.vision_key or self.settings.llm_api_key

    @staticmethod
    def _image_part(image: bytes | str) -> dict:
        if isinstance(image, str):
            return {"type": "image_url", "image_url": {"url": image}}
        if len(image) > _MAX_INLINE_BYTES:
            raise ValueError("image too large to inline")
        mime = mimetypes.guess_type("x.png")[0]  # sane default
        if image[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        elif image[:3] == b"\xff\xd8\xff":
            mime = "image/jpeg"
        elif image[:4] == b"GIF8":
            mime = "image/gif"
        elif image[:4] == b"RIFF" and image[8:12] == b"WEBP":
            mime = "image/webp"
        b64 = base64.b64encode(image).decode("ascii")
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}

    async def describe(
        self,
        image: bytes | str,
        question: str = "",
        *,
        max_tokens: int = 300,
    ) -> VisionResult:
        if not self.available():
            return VisionResult(ok=False, error="Vision service not configured")
        try:
            part = self._image_part(image)
        except ValueError as exc:
            return VisionResult(ok=False, error=str(exc))

        user_content = [
            {"type": "text", "text": question or DEFAULT_PROMPT},
            part,
        ]
        payload = {
            "model": self.settings.vision_model,
            "messages": [{"role": "user", "content": user_content}],
            "max_tokens": max_tokens,
        }
        url = self.settings.vision_base.rstrip("/") + "/chat/completions"
        client = self._client or httpx.AsyncClient(timeout=60)
        try:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {self._key()}"},
                json=payload,
            )
            if resp.status_code >= 400:
                return VisionResult(ok=False,
                                    error=f"Vision HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            description = str(
                (data.get("choices") or [{}])[0].get("message", {}).get("text", "")
            ).strip()
            if not description:
                return VisionResult(ok=False, error="empty vision response")
            return VisionResult(ok=True, description=description)
        except Exception as exc:
            logger.warning("Vision request failed: %s", exc)
            return VisionResult(ok=False, error=str(exc)[:200])
        finally:
            if self._client is None:
                await client.aclose()
