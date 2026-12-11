"""Control-plane REST routes and a bounded in-memory log ring (M15)."""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from src.config import Settings
from src.observability import redact
from src.persona.card import PersonaCard, with_worldbook_entries
from src.security.rbac import Role, permission_table

MAX_LOGS = 200
_log_ring: deque[str] = deque(maxlen=MAX_LOGS)


class RingHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
        except Exception:
            message = record.getMessage()
        _log_ring.append(redact(message, 1000))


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
        # Secrets are moved into the encrypted ring; the rest is hot-reloaded.
        return state.save_settings(payload).public_dict()

    @router.post("/api/settings/reload")
    async def reload_settings_endpoint() -> dict[str, Any]:
        return state.reload().public_dict()

    @router.get("/api/secrets")
    async def list_secrets() -> dict[str, Any]:
        return {"names": state.secrets.names()}

    @router.post("/api/secrets")
    async def set_secret(payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        value = str(payload.get("value", ""))
        try:
            state.secrets.set(name, value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if name in type(state.settings).SECRET_FIELDS:
            state.save_settings({name: f"@secret:{name}"})
        return {"name": name, "stored": True}

    @router.delete("/api/secrets/{name}")
    async def delete_secret(name: str) -> dict[str, bool]:
        removed = state.secrets.delete(name)
        if name in type(state.settings).SECRET_FIELDS:
            refs = state.settings.secret_refs()
            refs.pop(name, None)
            state.settings.save_overlay({type(state.settings).SECRET_REF_KEY: refs})
            state.apply_runtime_settings(state.settings.model_copy(update={name: ""}))
            state.reload()
        return {"removed": removed}

    @router.get("/api/logs")
    async def get_logs() -> list[str]:
        return list(_log_ring)

    # --- M13 privacy (S6.4) -------------------------------------------------
    @router.get("/api/privacy/export")
    async def privacy_export(user_id: str, tenant_id: str = "default") -> dict[str, Any]:
        return state.privacy.export(user_id, tenant_id)

    @router.post("/api/privacy/delete")
    async def privacy_delete(payload: dict[str, Any]) -> dict[str, Any]:
        user_id = str(payload.get("user_id", "")).strip()
        if not user_id:
            raise HTTPException(400, "缺少 user_id")
        counts = state.privacy.erase(user_id, str(payload.get("tenant_id", "default")))
        return {"user_id": user_id, "deleted": counts}

    @router.post("/api/privacy/retention")
    async def privacy_retention() -> dict[str, Any]:
        return state.privacy.enforce_retention()

    # --- S6.5 rate-limit status --------------------------------------------
    @router.get("/api/ratelimit/status")
    async def ratelimit_status() -> dict[str, Any]:
        return state.limiter.snapshot()

    # --- M16 observability --------------------------------------------------
    @router.get("/api/traces")
    async def list_traces(limit: int = 50) -> list[dict[str, Any]]:
        return state.traces.list(min(max(limit, 1), 200))

    @router.get("/api/traces/{trace_id}")
    async def get_trace(trace_id: str) -> list[dict[str, Any]]:
        return state.traces.get(trace_id)

    @router.post("/api/traces/{trace_id}/flush")
    async def flush_trace(trace_id: str) -> dict[str, bool]:
        return {"exported": await state.traces.flush(trace_id)}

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

    # --- S5.1: complete control console -------------------------------------
    @router.get("/api/dashboard")
    async def dashboard() -> dict[str, Any]:
        return {
            "app": state.settings.app_name,
            "llm_mode": state.settings.llm_mode,
            "stats": state.repo.stats(),
            "server_time": time.time(),
            "scheduler_running": state.scheduler._scheduler.running,
        }

    @router.get("/api/permissions")
    async def permissions() -> dict[str, Any]:
        return {
            "table": permission_table(),
            "roles": [role.value for role in Role],
        }

    @router.get("/api/audit")
    async def audit(
        limit: int = 50,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
    ) -> list[dict[str, Any]]:
        rows = state.repo.list_audit(min(max(limit, 1), 200))
        user_id = str(x_user_id or "")
        privileged = bool(user_id) and state.access.directory.can(user_id, "audit.read")
        if not privileged:
            # Crisis events are restricted to administrators (S6.2).
            rows = [row for row in rows
                    if not str(row.get("action", "")).startswith("crisis.")]
        return rows

    @router.get("/api/users")
    async def list_users() -> list[dict[str, Any]]:
        return state.repo.list_users()

    @router.post("/api/users")
    async def create_user(payload: dict[str, Any]) -> dict[str, Any]:
        user_id = str(payload.get("id", "")).strip()
        if not user_id:
            raise HTTPException(400, "缺少用户 id")
        try:
            role = Role(str(payload.get("role", "user")))
        except ValueError as exc:
            raise HTTPException(400, "无效角色") from exc
        state.repo.add_user(
            user_id=user_id,
            tenant_id=str(payload.get("tenant_id", "default")),
            username=str(payload.get("username", user_id)),
            role=role.value,
        )
        state.access.directory.set_role(user_id, role)
        state.repo.append_audit("console", "user.create", user_id, "info", {"role": role.value})
        return {"id": user_id, "role": role.value}

    @router.post("/api/users/{user_id}/role")
    async def change_user_role(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            role = Role(str(payload.get("role", "")))
        except ValueError as exc:
            raise HTTPException(400, "无效角色") from exc
        if not state.repo.set_user_role(user_id, role.value):
            raise HTTPException(404, "用户不存在")
        state.access.directory.set_role(user_id, role)
        state.repo.append_audit("console", "user.role", user_id, "info", {"role": role.value})
        return {"id": user_id, "role": role.value}

    @router.delete("/api/users/{user_id}")
    async def remove_user(user_id: str) -> dict[str, bool]:
        removed = state.repo.delete_user(user_id)
        state.repo.append_audit("console", "user.delete", user_id, "info", {})
        return {"removed": removed}

    @router.get("/api/personas")
    async def list_personas() -> list[dict[str, Any]]:
        return state.repo.list_personas()

    @router.post("/api/personas")
    async def save_persona(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            card = PersonaCard.from_dict(payload)
        except Exception as exc:
            raise HTTPException(400, f"角色卡格式错误：{exc}") from exc
        state.repo.save_persona_card(card.id, card.name, card.to_dict())
        state.repo.append_audit("console", "persona.save", card.id, "info", {})
        return {"id": card.id, "name": card.name}

    @router.post("/api/personas/{card_id}/activate")
    async def activate_persona(card_id: str) -> dict[str, Any]:
        row = state.repo.get_persona_card(card_id)
        if not row:
            raise HTTPException(404, "角色卡不存在")
        # World-book table entries are the editable console view of the card.
        card = with_worldbook_entries(
            PersonaCard.from_dict(row["card"]),
            state.repo.list_worldbook_entries(persona_id=card_id),
        )
        state.repo.activate_persona(card_id)
        state.context.set_persona(card)
        state.repo.append_audit("console", "persona.activate", card_id, "info", {})
        return {"id": card_id, "active": True}

    @router.delete("/api/personas/{card_id}")
    async def remove_persona(card_id: str) -> dict[str, bool]:
        return {"removed": state.repo.delete_persona(card_id)}

    @router.get("/api/worldbook")
    async def list_worldbook(persona_id: str | None = None) -> list[dict[str, Any]]:
        return state.repo.list_worldbook_entries(persona_id)

    @router.post("/api/worldbook")
    async def create_worldbook(payload: dict[str, Any]) -> dict[str, Any]:
        entry_id = state.repo.add_worldbook_entry(
            payload, persona_id=str(payload.get("persona_id", ""))
        )
        return {"id": entry_id}

    @router.post("/api/worldbook/{entry_id}")
    async def update_worldbook(entry_id: int, payload: dict[str, Any]) -> dict[str, bool]:
        return {"updated": state.repo.update_worldbook_entry(entry_id, payload)}

    @router.delete("/api/worldbook/{entry_id}")
    async def remove_worldbook(entry_id: int) -> dict[str, bool]:
        return {"removed": state.repo.delete_worldbook_entry(entry_id)}

    @router.get("/api/tasks")
    async def list_tasks() -> dict[str, Any]:
        return {
            "tasks": state.repo.list_tasks(),
            "reminders": state.repo.list_reminders(status=None),
            "scheduled_ids": sorted(state.scheduler._scheduled),
        }

    @router.post("/api/tasks")
    async def create_task(payload: dict[str, Any]) -> dict[str, Any]:
        kind = str(payload.get("kind", "")).strip()
        if not kind:
            raise HTTPException(400, "缺少任务类型")
        task_id = state.repo.add_task(
            kind,
            tenant_id=str(payload.get("tenant_id", "default")),
            cron_expr=str(payload.get("cron_expr", "")),
            payload=payload.get("payload") or {},
        )
        return {"id": task_id}

    @router.post("/api/tasks/{task_id}/enabled")
    async def toggle_task(task_id: int, payload: dict[str, bool]) -> dict[str, bool]:
        return {"updated": state.repo.set_task_enabled(task_id, bool(payload.get("enabled")))}

    @router.post("/api/tasks/reminder")
    async def create_reminder(payload: dict[str, Any]) -> dict[str, Any]:
        created = state.reminders.create_from_text(
            str(payload.get("text", "")),
            tenant_id=str(payload.get("tenant_id", "default")),
            session_key=str(payload.get("session_key", "default::web::console")),
            user_id=str(payload.get("user_id", "user")),
        )
        if not created:
            raise HTTPException(400, "无法从文本解析出时间")
        reminder_id, parsed = created
        state.scheduler.arm(reminder_id)
        return {"id": reminder_id, "message": parsed.message, "fire_at": parsed.fire_at,
                "recurrence": parsed.recurrence}

    # --- M16 signed updates -------------------------------------------------
    @router.get("/api/update/status")
    async def update_status() -> dict[str, Any]:
        return state.updater.status()

    def _update_paths(payload: dict[str, Any]) -> tuple[str, str]:
        package = str(payload.get("package_path") or state.settings.update_package)
        signature = str(payload.get("signature_path") or state.settings.update_signature)
        if not package or not signature:
            raise HTTPException(400, "未配置更新包与签名路径")
        return package, signature

    @router.post("/api/update/check")
    async def update_check(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from src.ops import UpdateError

        try:
            return state.updater.verify(*_update_paths(payload or {}))
        except UpdateError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/api/update/confirm")
    async def update_confirm(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from src.ops import UpdateError

        try:
            return state.updater.confirm(*_update_paths(payload or {}))
        except UpdateError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/api/update/rollback")
    async def update_rollback(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from src.ops import UpdateError

        try:
            backup = (payload or {}).get("backup_path")
            return state.updater.rollback(str(backup) if backup else None)
        except UpdateError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/api/llm/test")
    async def llm_test(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """One tiny live request; errors are returned as data, never raise."""
        text = "只回复：ok"
        messages = [{"role": "user", "content": text}]
        try:
            result = await state.gateway.chat(messages)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": result.mode != "fallback", "mode": result.mode,
                "model": result.model, "reply": result.content[:80]}

    return router
