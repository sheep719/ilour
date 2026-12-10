"""ASR (speech-to-text) service, S4.1.

Client for the OpenAI-compatible ``POST /audio/transcriptions`` endpoint.
Deployment decision (2026-12-10): cloud API (e.g. SenseVoice served behind a
compatible gateway) — no local GPU. The key falls back to the LLM gateway
key, and an unconfigured base URL disables the service (``available()`` is
False, calls return a soft error instead of raising).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from src.config import Settings, get_settings

logger = logging.getLogger(__name__)

_MIME_BY_SUFFIX = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
}


@dataclass
class ASRResult:
    ok: bool
    text: str = ""
    error: str = ""
    duration_seconds: float | None = None


class ASRService:
    def __init__(self, settings: Settings | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client

    def available(self) -> bool:
        return bool(self.settings.asr_base)

    def _key(self) -> str:
        return self.settings.asr_key or self.settings.llm_api_key

    async def transcribe(
        self,
        audio: bytes,
        filename: str = "audio.wav",
        language: str = "zh",
    ) -> ASRResult:
        if not self.available():
            return ASRResult(ok=False, error="ASR service not configured")
        if not audio:
            return ASRResult(ok=False, error="empty audio payload")

        suffix = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ".wav"
        mime = _MIME_BY_SUFFIX.get(suffix, "audio/wav")
        url = self.settings.asr_base.rstrip("/") + "/audio/transcriptions"

        client = self._client or httpx.AsyncClient(timeout=60)
        try:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {self._key()}"},
                files={"file": (filename, audio, mime)},
                data={"model": self.settings.asr_model, "language": language},
            )
            if resp.status_code >= 400:
                return ASRResult(ok=False,
                                 error=f"ASR HTTP {resp.status_code}: {resp.text[:200]}")
            payload = resp.json()
            return ASRResult(ok=True, text=str(payload.get("text", "")).strip())
        except Exception as exc:
            logger.warning("ASR request failed: %s", exc)
            return ASRResult(ok=False, error=str(exc)[:200])
        finally:
            if self._client is None:
                await client.aclose()
