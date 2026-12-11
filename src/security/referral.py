"""S6.2 fixed crisis referral wording, audit trail and admin notification.

The wording is deliberately fixed: no role-play, no medical advice, no
negotiation. It is applied whenever the crisis pipeline returns HIGH, before
any persona or generation node runs. The audit record stores only metadata —
never the user's raw text — and admin notifications follow the same rule.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from src.config import Settings
from src.security.crisis import CrisisAssessment

logger = logging.getLogger(__name__)

REFERRAL_TEMPLATE = (
    "我听见你现在很难受，先停一下，我在这儿陪你说几句话。\n"
    "你并不孤单，有人愿意认真听你讲。\n"
    "如果你愿意，现在就联系一个真实的人：{hotline}。\n"
    "如果此刻有危险，请立刻联系身边信任的人，或拨打当地紧急电话。\n"
    "我不是专业医疗人员，不能替你做诊断，也不会给你医疗建议；"
    "把专业的事交给受过训练的人，是更安全的选择。"
)


def render_referral(hotline: str) -> str:
    """Return the reviewed, non-negotiable support message."""
    return REFERRAL_TEMPLATE.format(hotline=str(hotline or "").strip())


class CrisisReferral:
    """Produces the hold message and records a minimal, auditable event."""

    def __init__(
        self,
        repo: Any,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.repo = repo
        self.settings = settings
        self._client = client

    def audit(self, session_key: str, assessment: CrisisAssessment) -> None:
        detail = {
            "level": assessment.level.value,
            "layer": assessment.layer,
            "reasons": list(assessment.reasons),
            "matched": list(assessment.matched),
            "reviewed": assessment.reviewed,
        }
        self.repo.append_audit(
            "crisis", "crisis.hit", session_key, "high", detail
        )

    async def notify(self, session_key: str, assessment: CrisisAssessment) -> bool:
        """Best-effort webhook notice; never carries user text or secrets."""
        url = str(getattr(self.settings, "crisis_admin_webhook", "") or "").strip()
        if not url:
            return False
        payload = {
            "event": "crisis.hit",
            "session_key": session_key,
            "level": assessment.level.value,
            "layer": assessment.layer,
            "matched": list(assessment.matched),
            "at": time.time(),
        }
        client = self._client or httpx.AsyncClient(timeout=5.0)
        owns_client = self._client is None
        try:
            response = await client.post(url, json=payload)
            return 200 <= response.status_code < 300
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("crisis admin notification failed: %s", exc)
            return False
        finally:
            if owns_client:
                await client.aclose()

    async def handle(self, session_key: str, assessment: CrisisAssessment) -> str:
        """Emit audit + optional notice, then return the fixed wording."""
        self.audit(session_key, assessment)
        if getattr(self.settings, "crisis_notify_admin", False):
            await self.notify(session_key, assessment)
        return render_referral(self.settings.crisis_hotline)
