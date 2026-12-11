"""FastAPI application factory wiring M01/M04/M05/M06/M15 together."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.adapters.web import WebAdapter, build_chat_router
from src.adapters.generic import GenericProtocolAdapter
from src.config import Settings, get_settings, reload_settings
from src.persona.card import PersonaCard, with_worldbook_entries
from src.core.session import SessionManager
from src.llm.gateway import LLMGateway
from src.models.message import Segment, OutboundMessage
from src.orchestrator import Orchestrator
from src.storage.repository import SQLiteRepository
from src.reminder.scheduler import ReminderScheduler
from src.reminder.store import ReminderStore
from src.security.rbac import AccessControl
from src.security.guardrails import Guardrails
from src.security.privacy import PrivacyService
from src.security.ratelimit import RateLimiter
from src.security.referral import CrisisReferral
from src.security.secrets import SecretRing
from src.observability import OTLPExporter, TraceCollector, attach_structured_logging
from src.ops import UpdateManager
from src.memory.l3 import SemanticMemory
from src.memory.l4 import LLMSummarizer, SummaryMemory
from src.tools.search import DDGSBackend, NullBackend, SearchTool
from src.emotion.state import StoredEmotionTracker
from src.media import (
    ASRService,
    ImageGenService,
    MediaStore,
    TTSService,
    VisionService,
    VoicePipeline,
)
from src.context import ContextAssembler
from src.api.routes import build_control_router


class AppState:
    """Container for runtime singletons, also handy for tests."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.gateway = LLMGateway(settings=self.settings)
        self.repo = SQLiteRepository(self.settings.db_path)
        self.semantic = SemanticMemory(self.repo)
        self.summary = SummaryMemory(self.repo, LLMSummarizer(self.gateway))
        self.context = ContextAssembler(semantic=self.semantic, summary=self.summary)
        attach_structured_logging()
        exporter = (
            OTLPExporter(self.settings.otel_endpoint, self.settings.otel_headers_json)
            if self.settings.otel_endpoint else None
        )
        self.traces = TraceCollector(max_traces=200, exporter=exporter)
        self.orchestrator = Orchestrator(
            gateway=self.gateway,
            settings=self.settings,
            context_provider=self.context,
            tracer=self.traces if self.settings.trace_enabled else None,
            crisis_referral=CrisisReferral(self.repo, self.settings),
            guardrails=Guardrails(self.repo),
        )
        self.web_adapter = WebAdapter()

        # Web search: real DuckDuckGo backend when ddgs is installed,
        # graceful NullBackend otherwise.
        try:
            self.search = SearchTool([DDGSBackend(proxy=self.settings.search_proxy)])
        except RuntimeError:
            self.search = SearchTool([NullBackend()])

        async def turn_handler(key: str, text: str, history: list[dict[str, str]]) -> list[Segment]:
            state = await self.orchestrator.run_turn(text, session_key=key, history=history)
            return state["segments"]  # type: ignore[return-value]

        self.limiter = RateLimiter(
            per_user=self.settings.ratelimit_per_user,
            per_tenant=self.settings.ratelimit_per_tenant,
            global_limit=self.settings.ratelimit_global,
            window_seconds=self.settings.ratelimit_window,
        )
        self.sessions = SessionManager(
            turn_handler, settings=self.settings, repository=self.repo,
            limiter=self.limiter,
        )
        self.sessions.add_sender(self.web_adapter.send)

        # Media services (Phase 4): cloud API clients + storage.
        self.asr = ASRService(self.settings)
        self.tts = TTSService(self.settings)
        self.vision = VisionService(self.settings)
        self.imagegen = ImageGenService(self.settings)
        self.voice = VoicePipeline(self.asr, StoredEmotionTracker(self.repo))
        self.media_store = MediaStore(
            self.settings.media_dir,
            max_bytes=self.settings.media_max_bytes,
            retention_hours=self.settings.media_retention_hours,
        )

        # Generic webhook adapter (S3.8): enabled when a secret is configured.
        self.generic_adapter = GenericProtocolAdapter(
            self.settings.generic_adapter_secret,
            outbound_url=self.settings.generic_outbound_url,
        )

        async def on_generic_message(message) -> None:
            key = f"default::generic::{message.chat_id}"
            self.sessions.submit(key, message.text)

        self.generic_adapter.on_message(on_generic_message)
        self.sessions.add_sender(self.generic_adapter.send)

        # S5.2 secret ring: encrypted values in SQLite, master key in data/.
        self.secrets = SecretRing(
            self.repo, Path(self.settings.data_dir) / ".secret.key"
        )
        self.apply_runtime_settings(self.settings.resolve_secrets(self.secrets))

        # Activate the persona stored by the console, if any.
        active = self.repo.active_persona()
        if active:
            card = with_worldbook_entries(
                PersonaCard.from_dict(active["card"]),
                self.repo.list_worldbook_entries(persona_id=active["id"]),
            )
            self.context.set_persona(card)

        # M13 access control + M11 scheduler (S5.1 control plane wiring).
        self.access = AccessControl()
        self.reminders = ReminderStore(self.repo)
        self.privacy = PrivacyService(
            self.repo, self.settings.privacy_days, media_store=self.media_store
        )

        async def deliver_reminder(session_key: str, message: str) -> None:
            chat_id = session_key.split("::")[-1] if "::" in session_key else session_key
            await self.web_adapter.send(OutboundMessage.from_text(
                message, session_key=session_key, chat_id=chat_id
            ))

        self.scheduler = ReminderScheduler(self.reminders, deliver_reminder)
        self.updater = UpdateManager(
            Path(__file__).resolve().parents[2], self.repo, self.secrets,
            backup_dir=self.settings.backup_dir,
        )

    # --- hot reload (S5.2) -------------------------------------------------
    def apply_runtime_settings(self, fresh: Settings) -> None:
        """Point every long-lived component at the new settings object."""
        self.settings = fresh
        for component in (self.gateway, self.orchestrator, self.sessions,
                          self.asr, self.tts, self.vision, self.imagegen):
            component.settings = fresh
        if self.gateway._client is not None:
            try:
                self.gateway._client.timeout = httpx.Timeout(fresh.request_timeout)
            except Exception:
                pass
        try:
            self.search = SearchTool([DDGSBackend(proxy=fresh.search_proxy)])
        except RuntimeError:
            self.search = SearchTool([NullBackend()])
        self.generic_adapter.secret = fresh.generic_adapter_secret
        self.generic_adapter.outbound_url = fresh.generic_outbound_url
        self.generic_adapter.outbound_secret = fresh.generic_adapter_secret
        self.media_store.max_bytes = fresh.media_max_bytes
        self.media_store.retention_hours = fresh.media_retention_hours
        if hasattr(self, "traces"):
            self.traces.exporter = (
                OTLPExporter(fresh.otel_endpoint, fresh.otel_headers_json)
                if fresh.otel_endpoint else None
            )
        if hasattr(self.orchestrator, "crisis"):
            self.orchestrator.crisis.llm_review = fresh.crisis_llm_review
        if getattr(self.orchestrator, "crisis_referral", None) is not None:
            self.orchestrator.crisis_referral.settings = fresh
        if hasattr(self, "privacy"):
            self.privacy.privacy_days = max(1, fresh.privacy_days)
        if hasattr(self, "limiter"):
            self.limiter.limits = {
                "user": max(1, fresh.ratelimit_per_user),
                "tenant": max(1, fresh.ratelimit_per_tenant),
                "global": max(1, fresh.ratelimit_global),
            }
            self.limiter.window = max(1.0, fresh.ratelimit_window)

    def load_settings(self) -> Settings:
        return self.settings.apply_overlay().resolve_secrets(self.secrets)

    def save_settings(self, updates: dict[str, Any]) -> Settings:
        """Persist non-secret config and move secrets into the encrypted ring."""
        refs = self.settings.secret_refs()
        clean: dict[str, Any] = {}
        for key, value in updates.items():
            if key in Settings.SECRET_FIELDS:
                text = str(value or "")
                if text.startswith("@secret:"):
                    refs[key] = text
                elif text:
                    self.secrets.set(key, text)
                    refs[key] = f"@secret:{key}"
                else:
                    refs.pop(key, None)
            else:
                clean[key] = value
        self.settings.save_overlay(clean)
        self.settings.save_overlay({Settings.SECRET_REF_KEY: refs})
        fresh = self.load_settings()
        self.apply_runtime_settings(fresh)
        return fresh

    def reload(self) -> Settings:
        """Reload config/persona from disk without recreating the app."""
        reload_settings()
        fresh = self.load_settings()
        self.apply_runtime_settings(fresh)
        active = self.repo.active_persona()
        card = None
        if active:
            card = with_worldbook_entries(
                PersonaCard.from_dict(active["card"]),
                self.repo.list_worldbook_entries(persona_id=active["id"]),
            )
        self.context.set_persona(card)
        return fresh


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the persistent scheduler with the app, stop it on shutdown."""
    state: AppState = app.state.ec
    state.scheduler.start()
    try:
        yield
    finally:
        await state.scheduler.shutdown()


def create_app(settings: Settings | None = None) -> FastAPI:
    state = AppState(settings)
    app = FastAPI(title=state.settings.app_name, version="0.1.0", lifespan=lifespan)
    app.state.ec = state

    # Chat WebSocket routes bound directly to the session manager.
    app.include_router(
        build_chat_router(
            submit=lambda key, text: state.sessions.submit(key, text),
            interject=state.sessions.interject,
            adapter=state.web_adapter,
        )
    )
    # Control-plane REST routes (settings, logs, mock, health).
    app.include_router(build_control_router(state))

    static_dir = Path(__file__).resolve().parent.parent / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(str(static_dir / "index.html"))

        # --- S7.1: standalone PWA client -----------------------------------
        # Manifest / service worker must live at the root scope so the SW can
        # control the whole origin. Content types follow the PWA spec.
        @app.get("/client", include_in_schema=False)
        @app.get("/client/", include_in_schema=False)
        async def client_page() -> FileResponse:
            return FileResponse(str(static_dir / "client.html"))

        @app.get("/manifest.webmanifest", include_in_schema=False)
        async def manifest() -> FileResponse:
            return FileResponse(
                str(static_dir / "manifest.webmanifest"),
                media_type="application/manifest+json",
            )

        @app.get("/sw.js", include_in_schema=False)
        async def service_worker() -> FileResponse:
            return FileResponse(
                str(static_dir / "sw.js"),
                media_type="application/javascript",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )

        @app.get("/icon.svg", include_in_schema=False)
        async def icon() -> FileResponse:
            return FileResponse(str(static_dir / "icon.svg"), media_type="image/svg+xml")

    return app


# Module-level ASGI app so ``uvicorn src.api.app:app`` works directly.
app = create_app()
