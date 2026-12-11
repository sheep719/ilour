"""S6.2 acceptance: fixed referral wording, restricted audit, safe notices."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.security.crisis import CrisisAssessment, RiskLevel
from src.security.rbac import Role
from src.security.referral import CrisisReferral, render_referral


def make_settings(tmp_path) -> Settings:
    data = tmp_path / "data"
    return Settings(
        data_dir=str(data),
        db_path=str(data / "ilour.db"),
        media_dir=str(tmp_path / "media"),
        system_prompt="你是陪伴者",
    )


def assessment() -> CrisisAssessment:
    return CrisisAssessment(
        RiskLevel.HIGH, "rules", ["first-person self-harm wording"], ["自杀"]
    )


def test_referral_wording_is_fixed_and_non_medical():
    text = render_referral("全国热线 12356")
    assert "12356" in text
    assert "我不是专业医疗人员" in text
    assert "医疗建议" in text
    assert "紧急电话" in text
    assert "你并不孤单" in text


@pytest.mark.asyncio
async def test_referral_writes_minimal_audit(tmp_path):
    app = create_app(make_settings(tmp_path))
    state = app.state.ec
    referral = CrisisReferral(state.repo, state.settings)

    reply = await referral.handle("s6::web::u1", assessment())
    assert "我不是专业医疗人员" in reply

    hits = [r for r in state.repo.list_audit(50) if r["action"] == "crisis.hit"]
    assert len(hits) == 1
    assert hits[0]["risk_level"] == "high"
    assert hits[0]["target"] == "s6::web::u1"
    detail = hits[0]["detail"]
    assert set(detail) == {"level", "layer", "reasons", "matched", "reviewed"}
    assert "user_text" not in detail


@pytest.mark.asyncio
async def test_admin_notification_carries_no_user_text(tmp_path):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    settings = make_settings(tmp_path)
    settings.crisis_notify_admin = True
    settings.crisis_admin_webhook = "https://example.invalid/hook"
    app = create_app(settings)
    state = app.state.ec
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    referral = CrisisReferral(state.repo, settings, client=client)

    try:
        delivered = await referral.handle("s6::web::u2", assessment())
    finally:
        await client.aclose()

    assert delivered and seen
    payload = seen[0]
    assert payload["event"] == "crisis.hit"
    assert payload["level"] == "high"
    assert "user_text" not in payload
    assert "我想自杀" not in json.dumps(payload, ensure_ascii=False)


def test_crisis_audit_is_admin_only(tmp_path):
    app = create_app(make_settings(tmp_path))
    state = app.state.ec
    state.repo.append_audit("crisis", "crisis.hit", "s6::web::u3", "high", "{}")

    with TestClient(app) as client:
        plain = client.get("/api/audit").json()
        assert all(row["action"] != "crisis.hit" for row in plain)

        state.access.directory.set_role("boss", Role.OWNER)
        admin = client.get("/api/audit", headers={"X-User-Id": "boss"}).json()
        assert any(row["action"] == "crisis.hit" for row in admin)


@pytest.mark.asyncio
async def test_high_risk_turn_uses_referral_and_audits(tmp_path):
    app = create_app(make_settings(tmp_path))
    state = app.state.ec
    result = await state.orchestrator.run_turn("我想自杀", session_key="s6::web::u4")

    assert result["crisis_high"] is True
    assert "我不是专业医疗人员" in result["reply"]
    hits = [r for r in state.repo.list_audit(50) if r["action"] == "crisis.hit"]
    assert hits and hits[0]["target"] == "s6::web::u4"
