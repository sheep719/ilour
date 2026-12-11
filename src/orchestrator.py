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
from src.security.crisis import CrisisPipeline
from src.security.guardrails import Guardrails, REFUSAL_REPLY, SAFETY_BOUNDARIES
from src.security.referral import CrisisReferral, render_referral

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
    crisis: dict[str, Any]
    crisis_high: bool
    guardrail: dict[str, Any]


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
        crisis: CrisisPipeline | None = None,
        crisis_referral: CrisisReferral | None = None,
        guardrails: Guardrails | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.gateway = gateway or LLMGateway(settings=self.settings)
        self.context_provider = context_provider
        self.tracer = tracer
        self.crisis = crisis or CrisisPipeline(
            gateway=self.gateway, llm_review=self.settings.crisis_llm_review
        )
        self.crisis_referral = crisis_referral
        self.guardrails = guardrails or Guardrails()
        self.graph = self._build_graph()

    def _build_graph(self):
        builder = StateGraph(TurnState)
        builder.add_node("guard", self._guard)
        builder.add_node("prepare", self._prepare)
        builder.add_node("generate", self._generate)
        builder.add_node("segment", self._segment)
        builder.set_entry_point("guard")

        def after_guard(state: TurnState) -> str:
            blocked = state.get("crisis_high") or (state.get("guardrail") or {}).get("action") == "refuse"
            return "blocked" if blocked else "continue"

        builder.add_conditional_edges(
            "guard", after_guard, {"blocked": END, "continue": "prepare"}
        )
        builder.add_edge("prepare", "generate")
        builder.add_edge("generate", "segment")
        builder.add_edge("segment", END)
        return builder.compile()

    async def _guard(self, state: TurnState) -> dict[str, Any]:
        """M13 safety hook: HIGH risk / jailbreak never reaches generation."""
        text = state.get("user_text", "")
        assessment = await self.crisis.assess(text)
        data = assessment.to_dict()
        if assessment.is_high:
            if self.crisis_referral is not None:
                reply = await self.crisis_referral.handle(
                    state.get("session_key", ""), assessment
                )
            else:
                reply = render_referral(self.settings.crisis_hotline)
            return {
                "crisis": data, "crisis_high": True, "reply": reply,
                "segments": [Segment.text(reply)], "usage": {"mode": "crisis"},
            }

        guard = self.guardrails.inspect(text)
        guard_data = guard.to_dict()
        if guard.blocked:
            self.guardrails.audit(state.get("session_key", ""), guard)
            return {
                "crisis": data, "crisis_high": False, "guardrail": guard_data,
                "reply": REFUSAL_REPLY, "segments": [Segment.text(REFUSAL_REPLY)],
                "usage": {"mode": "guardrail"},
            }
        return {"crisis": data, "crisis_high": False, "guardrail": guard_data}

    async def _prepare(self, state: TurnState) -> dict[str, Any]:
        system_text = f"{self.settings.system_prompt}\n\n{SAFETY_BOUNDARIES}"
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
        safe_reply = self.guardrails.sanitize_output(state.get("reply", ""))
        return {
            "reply": safe_reply,
            "segments": split_segments(safe_reply, self.settings.sentence_delimiters),
        }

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
                "crisis_level": (final.get("crisis") or {}).get("level", "none"),
            }, status="error" if final.get("error") else "ok")
            if self.tracer.exporter:
                asyncio.create_task(self.tracer.flush(trace_id))
        return final
