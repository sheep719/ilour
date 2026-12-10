"""Control-plane REST routes and a bounded in-memory log ring (M15 minimal)."""

from __future__ import annotations

import logging
from collections import deque
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.config import Settings

MAX_LOGS = 200
_log_ring: deque[str] = deque(maxlen=MAX_LOGS)


class RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        _log_ring.append(self.format(record))


_ring_handler = RingHandler(level=logging.INFO)
_ring_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))


def attach_log_capture() -> None:
    root = logging.getLogger()
    if _ring_handler not in root.handlers:
        root.addHandler(_ring_handler)


attach_log_capture()


def build_control_router(state: Any) -> APIRouter:
    router = APIRouter()

    @router.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "app": state.settings.app_name}

    @router.get("/api/settings")
    async def get_settings_public() -> dict[str, Any]:
        # Never expose the API key in plaintext.
        return state.settings.public_dict()

    @router.post("/api/settings")
    async def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
        state.settings.save_overlay(payload)
        from src.config import reload_settings

        fresh = reload_settings()
        state.settings = fresh
        return fresh.public_dict()

    @router.get("/api/logs")
    async def get_logs() -> list[str]:
        return list(_log_ring)

    @router.post("/api/chat/mock")
    async def chat_mock(payload: dict[str, Any]) -> JSONResponse:
        """Inject a fake message through the full orchestrator path for debugging."""
        text = str(payload.get("text", ""))
        session_key = str(payload.get("session_key", "mock::web::local"))
        result = await state.orchestrator.run_turn(text, session_key=session_key)
        return JSONResponse(
            {
                "reply": result.get("reply", ""),
                "segments": [s.model_dump() for s in result.get("segments", [])],
                "usage": result.get("usage", {}),
            }
        )

    @router.post("/api/chat/stop")
    async def chat_stop(payload: dict[str, Any]) -> dict[str, bool]:
        await state.sessions.force_stop(str(payload.get("session_key", "")))
        return {"stopped": True}

    @router.post("/api/chat/interject")
    async def chat_interject(payload: dict[str, Any]) -> dict[str, bool]:
        state.sessions.interject(str(payload.get("session_key", "")), str(payload.get("text", "")))
        return {"interjected": True}

    # --- generic protocol adapter (M01/S3.8) --------------------------------
    @router.post("/api/adapter/generic")
    async def generic_webhook(request: Request) -> dict[str, Any]:
        token = request.headers.get("X-Adapter-Token", "")
        payload = await request.json()
        return await state.generic_adapter.handle_webhook(token, payload)

    # --- media endpoints (Phase 4) -------------------------------------------
    @router.post("/api/media/voice")
    async def media_voice(payload: dict[str, Any]) -> dict[str, Any]:
        """Voice message -> transcript + emotion + tone hint."""
        import base64 as b64

        audio = b64.b64decode(payload.get("audio_b64", ""))
        outcome = await state.voice.process(
            audio,
            tenant_id=str(payload.get("tenant_id", "default")),
            user_id=str(payload.get("user_id", "user")),
            session_id=str(payload.get("session_key", "default::web::local")),
            filename=str(payload.get("filename", "audio.wav")),
        )
        result: dict[str, Any] = {"ok": outcome.ok, "error": outcome.error}
        if outcome.ok:
            result.update(text=outcome.text, tone_hint=outcome.tone_hint,
                          emotion=outcome.emotion.to_dict())  # type: ignore[union-attr]
        return result

    @router.post("/api/media/tts")
    async def media_tts(payload: dict[str, Any]) -> dict[str, Any]:
        """Text -> audio bytes (base64); TTS-cleaning applied."""
        import base64 as b64

        result = await state.tts.synthesize(str(payload.get("text", "")))
        if not result.ok:
            return {"ok": False, "error": result.error}
        return {"ok": True, "audio_b64": b64.b64encode(result.audio).decode(),
                "mime": result.mime}

    @router.post("/api/media/describe")
    async def media_describe(payload: dict[str, Any]) -> dict[str, Any]:
        """Image (url or base64) -> description for the chat context."""
        import base64 as b64

        image: str | bytes
        if payload.get("image_url"):
            image = str(payload["image_url"])
        else:
            image = b64.b64decode(payload.get("image_b64", ""))
        result = await state.vision.describe(image,
                                             question=str(payload.get("question", "")))
        return {"ok": result.ok, "description": result.description, "error": result.error}

    @router.post("/api/media/image")
    async def media_image(payload: dict[str, Any]) -> dict[str, Any]:
        """Prompt -> generated image (url or base64); disabled if unconfigured."""
        import base64 as b64

        result = await state.imagegen.generate(str(payload.get("prompt", "")))
        if not result.ok:
            return {"ok": False, "error": result.error}
        out: dict[str, Any] = {"ok": True}
        if result.url:
            out["url"] = result.url
        if result.image:
            out["image_b64"] = b64.b64encode(result.image).decode()
        return out

    @router.get("/api/media/list")
    async def media_list() -> list[dict[str, Any]]:
        state.media_store.prune()  # housekeeping piggybacks on listing
        return state.media_store.list()

    return router
