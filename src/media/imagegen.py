"""Image generation service, S4.5.

Client for the OpenAI-compatible ``POST /images/generations`` endpoint
(cloud API deployment, 2026-12-10). Returns either a hosted URL or base64
bytes depending on what the provider answers. Disabled unless configured —
the ``/image`` command answers with a clear hint instead of failing hard.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass

import httpx

from src.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class ImageGenResult:
    ok: bool
    url: str = ""
    image: bytes = b""
    mime: str = "image/png"
    error: str = ""


class ImageGenService:
    def __init__(self, settings: Settings | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client

    def available(self) -> bool:
        return bool(self.settings.imagegen_base and self.settings.imagegen_model)

    def _key(self) -> str:
        return self.settings.imagegen_key or self.settings.llm_api_key

    async def generate(self, prompt: str, size: str = "1024x1024") -> ImageGenResult:
        if not self.available():
            return ImageGenResult(ok=False, error="Image generation not configured")
        prompt = prompt.strip()
        if not prompt:
            return ImageGenResult(ok=False, error="empty prompt")

        url = self.settings.imagegen_base.rstrip("/") + "/images/generations"
        payload = {"model": self.settings.imagegen_model,
                   "prompt": prompt, "n": 1, "size": size}
        client = self._client or httpx.AsyncClient(timeout=120)
        try:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {self._key()}"},
                json=payload,
            )
            if resp.status_code >= 400:
                return ImageGenResult(ok=False,
                                      error=f"ImageGen HTTP {resp.status_code}: {resp.text[:200]}")
            data = (resp.json().get("data") or [{}])[0]
            if data.get("url"):
                return ImageGenResult(ok=True, url=str(data["url"]))
            if data.get("b64_json"):
                return ImageGenResult(ok=True,
                                      image=base64.b64decode(data["b64_json"]))
            return ImageGenResult(ok=False, error="no image in response")
        except Exception as exc:
            logger.warning("image generation failed: %s", exc)
            return ImageGenResult(ok=False, error=str(exc)[:200])
        finally:
            if self._client is None:
                await client.aclose()
