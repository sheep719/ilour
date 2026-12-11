"""S6.5 acceptance: per-user/tenant/global limits and session enforcement."""

import asyncio

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.core.session import SessionManager
from src.security.ratelimit import RateLimiter


def test_fixed_window_counts_and_rejects():
    limiter = RateLimiter(per_user=2, per_tenant=100, global_limit=1000)
    assert limiter.allows("u1", "t1") is True
    assert limiter.allows("u1", "t1") is True
    result = limiter.check("u1", "t1")
    assert any(r.scope == "user" and not r.allowed for r in result)
    assert limiter.allows("u2", "t1") is True  # other user still allowed


def test_global_limit_is_shared():
    limiter = RateLimiter(per_user=100, per_tenant=100, global_limit=3)
    assert [limiter.allows(f"u{i}") for i in range(3)] == [True, True, True]
    assert limiter.allows("u4") is False


def test_tenant_limit_isolated():
    limiter = RateLimiter(per_user=100, per_tenant=2, global_limit=1000)
    assert limiter.allows("a", "t1") and limiter.allows("b", "t1")
    assert limiter.allows("c", "t1") is False
    assert limiter.allows("d", "t2") is True


def test_snapshot_reports_config():
    snap = RateLimiter(per_user=5).snapshot()
    assert snap["limits"]["user"] == 5
    assert "tracked_keys" in snap


def test_session_submit_drops_over_limit_before_queueing():
    async def handler(key, text, history):
        return []

    limiter = RateLimiter(per_user=2, per_tenant=100, global_limit=1000)
    mgr = SessionManager(handler, settings=Settings(queue_timeout=999), limiter=limiter)

    async def scenario():
        for _ in range(5):
            await mgr.submit("t::web::u1", "hello")
        return mgr.get("t::web::u1").pending

    pending = asyncio.run(scenario())
    assert pending == ["hello", "hello"]  # only two passed the limiter
    asyncio.run(mgr.close())


def test_ratelimit_status_endpoint(tmp_path):
    app = create_app(Settings(
        data_dir=str(tmp_path / "data"),
        db_path=str(tmp_path / "data" / "ilour.db"),
        media_dir=str(tmp_path / "media"),
    ))
    with TestClient(app) as client:
        body = client.get("/api/ratelimit/status").json()
        assert "limits" in body and "tracked_keys" in body
