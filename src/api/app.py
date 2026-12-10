"""FastAPI application factory wiring M01/M04/M05/M06/M15 together."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.adapters.web import WebAdapter, build_chat_router
from src.adapters.generic import GenericProtocolAdapter
from src.config import Settings, get_settings
from src.core.session import SessionManager
from src.llm.gateway import LLMGateway
from src.models.message import Segment, OutboundMessage
from src.orchestrator import Orchestrator
from src.storage.repository import SQLiteRepository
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
        self.orchestrator = Orchestrator(
            gateway=self.gateway,
            settings=self.settings,
            context_provider=self.context,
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

        self.sessions = SessionManager(
            turn_handler, settings=self.settings, repository=self.repo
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


def create_app(settings: Settings | None = None) -> FastAPI:
    state = AppState(settings)
    app = FastAPI(title=state.settings.app_name, version="0.1.0")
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

    return app


# Module-level ASGI app so ``uvicorn src.api.app:app`` works directly.
app = create_app()
