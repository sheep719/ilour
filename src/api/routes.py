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

    return router
