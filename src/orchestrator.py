"""M05 orchestrator: LangGraph state machine for one conversation turn.

Phase 1 minimal graph: prepare -> generate -> segment.
Later phases add guard / intent / recall / prompt / tool / writeback nodes without
changing callers (design 4.0). The graph only talks to module interfaces.
"""

from __future__ import annotations

import asyncio
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from collections.abc import Awaitable, Callable

from src.config import Settings, get_settings
from src.llm.gateway import LLMGateway
from src.models.message import Segment
from src.observability.tracing import TraceCollector, redact, trace_id_var

# Phase 2 context hook: (session_key, user_text, history) -> extra system text.
ContextProvider = Callable[[str, str, list[dict[str, str]]], Awaitable[str]]


class TurnState(TypedDict, total=False):
    session_key: str
    user_text: str
    history: list[dict[str, str]]
    _messages: list[dict[str, str]]
    persona: str
    reply: str
    segments: list[Segment]
    error: str
    usage: dict[str, Any]
    trace_id: str


def split_segments(text: str, delimiters: str = "$") -> list[Segment]:
    """Split a reply into text segments on the configured delimiter."""
    text = (text or "").strip()
    if not text:
        return []
    chunks = [c.strip() for c in text.replace("\x1e", delimiters).split(delimiters)]
    chunks = [c for c in chunks if c]
    return [Segment.text(c) for c in chunks] if chunks else [Segment.text(text)]


class Orchestrator:
    def __init__(
        self,
        gateway: LLMGateway | None = None,
        settings: Settings | None = None,
        context_provider: ContextProvider | None = None,
        tracer: TraceCollector | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.gateway = gateway or LLMGateway(settings=self.settings)
        self.context_provider = context_provider
        self.tracer = tracer
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(TurnState)
        builder.add_node("prepare", self._prepare)
        builder.add_node("generate", self._generate)
        builder.add_node("segment", self._segment)
        builder.set_entry_point("prepare")
        builder.add_edge("prepare", "generate")
        builder.add_edge("generate", "segment")
        builder.add_edge("segment", END)
        return builder.compile()

    async def _prepare(self, state: TurnState) -> dict[str, Any]:
        system_text = self.settings.system_prompt
        if self.context_provider is not None:
            try:
                extra = await self.context_provider(
                    state.get("session_key", "default"),
                    state["user_text"],
                    state.get("history", []),
                )
                if extra:
                    system_text = f"{system_text}\n\n{extra}"
            except Exception:  # context enrichment must never break a turn
                pass
        messages: list[dict[str, str]] = [{"role": "system", "content": system_text}]
        messages.extend(state.get("history", []))
        messages.append({"role": "user", "content": state["user_text"]})
        return {"_messages": messages}

    async def _generate(self, state: TurnState) -> dict[str, Any]:
        messages = state.get("_messages") or [
            {"role": "system", "content": self.settings.system_prompt},
            {"role": "user", "content": state["user_text"]},
        ]
        try:
            result = await self.gateway.chat(messages)
            return {"reply": result.content, "usage": dict(self.gateway.last_usage)}
        except Exception as exc:  # gateway normally handles its own errors
            return {"reply": "", "error": str(exc), "usage": {"mode": "error"}}

    async def _segment(self, state: TurnState) -> dict[str, Any]:
        return {"segments": split_segments(state.get("reply", ""), self.settings.sentence_delimiters)}

    async def run_turn(
        self,
        user_text: str,
        session_key: str = "default",
        history: list[dict[str, str]] | None = None,
    ) -> TurnState:
        """Execute one turn and return the full state (segments ready to send)."""
        initial: TurnState = {
            "session_key": session_key,
            "user_text": user_text,
            "history": history or [],
        }
        trace_id = self.tracer.new_trace_id() if self.tracer else ""
        initial["trace_id"] = trace_id
        token = trace_id_var.set(trace_id)
        span = self.tracer.start(
            trace_id, "turn",
            {"session_key": session_key, "user_text": redact(user_text, 200),
             "history_rounds": len(history or []) // 2},
        ) if self.tracer else None
        try:
            final = await self.graph.ainvoke(initial)
        except Exception as exc:
            if span and self.tracer:
                self.tracer.finish(span, {"error": redact(str(exc))}, status="error")
                if self.tracer.exporter:
                    asyncio.create_task(self.tracer.flush(trace_id))
            raise
        finally:
            trace_id_var.reset(token)

        if span and self.tracer:
            usage = final.get("usage") or {}
            messages = final.get("_messages") or []
            self.tracer.finish(span, {
                "prompt_chars": sum(len(str(m.get("content", ""))) for m in messages),
                "prompt_preview": redact(user_text, 200),
                "model": str(usage.get("model", "")),
                "mode": str(usage.get("mode", "")),
                "tokens": int(usage.get("total_tokens") or 0),
                "reply_chars": len(final.get("reply", "")),
                "segments": len(final.get("segments", [])),
            }, status="error" if final.get("error") else "ok")
            if self.tracer.exporter:
                asyncio.create_task(self.tracer.flush(trace_id))
        return final
