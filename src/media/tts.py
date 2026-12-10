"""TTS (text-to-speech) service, S4.2.

Client for the OpenAI-compatible ``POST /audio/speech`` endpoint (cloud API
deployment, 2026-12-10). Includes the text-cleaning pass the design calls
for: markdown, emoji/emote tags and long whitespace are stripped before
synthesis, because TTS engines read them literally. Output is raw audio
bytes ready to be wrapped in an ``audio`` message segment.

An unconfigured base URL disables the service; calls return a soft failure.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import httpx

from src.config import Settings, get_settings

logger = logging.getLogger(__name__)

_MARKDOWN_PAT = re.compile(r"[*_`#>|~]+")
_EMOJI_PAT = re.compile(
    "[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF\u2190-\u21FF\u2600-\u26FF]"
)
_WS_PAT = re.compile(r"\s{2,}")


def clean_for_speech(text: str) -> str:
    """Strip markup and symbols a TTS engine would read aloud."""
    cleaned = _MARKDOWN_PAT.sub("", text)
    cleaned = _EMOJI_PAT.sub("", cleaned)
    cleaned = _WS_PAT.sub(" ", cleaned)
    return cleaned.strip()


@dataclass
class TTSResult:
    ok: bool
    audio: bytes = b""
    mime: str = "audio/mpeg"
    error: str = ""


class TTSService:
    def __init__(self, settings: Settings | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings or get_settings()
        self._client = client

    def available(self) -> bool:
        return bool(self.settings.tts_base)

    def _key(self) -> str:
        return self.settings.tts_key or self.settings.llm_api_key

    async def synthesize(self, text: str, voice: str = "",
                         response_format: str = "mp3") -> TTSResult:
        if not self.available():
            return TTSResult(ok=False, error="TTS service not configured")
        cleaned = clean_for_speech(text)
        if not cleaned:
            return TTSResult(ok=False, error="nothing to synthesize after cleaning")

        payload: dict[str, str] = {
            "model": self.settings.tts_model,
            "input": cleaned,
            "voice": voice or self.settings.tts_voice or "default",
            "response_format": response_format,
        }
        url = self.settings.tts_base.rstrip("/") + "/audio/speech"
        client = self._client or httpx.AsyncClient(timeout=120)
        try:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {self._key()}"},
                json=payload,
            )
            if resp.status_code >= 400:
                return TTSResult(ok=False,
                                 error=f"TTS HTTP {resp.status_code}: {resp.text[:200]}")
            audio = resp.content
            if not audio:
                return TTSResult(ok=False, error="empty audio response")
            mime = {"mp3": "audio/mpeg", "wav": "audio/wav",
                    "opus": "audio/ogg"}.get(response_format, "audio/mpeg")
            return TTSResult(ok=True, audio=audio, mime=mime)
        except Exception as exc:
            logger.warning("TTS request failed: %s", exc)
            return TTSResult(ok=False, error=str(exc)[:200])
        finally:
            if self._client is None:
                await client.aclose()
