"""S5.2 acceptance: encrypted secret references and live configuration reload."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.security.secrets import SecretRing
from src.storage.repository import SQLiteRepository


def make_client(tmp_path, **over) -> TestClient:
    settings = Settings(
        data_dir=str(tmp_path),
        db_path=str(tmp_path / "ilour.db"),
        media_dir=str(tmp_path / "media"),
        **over,
    )
    return TestClient(create_app(settings))


def test_secret_ring_roundtrip_and_ciphertext(tmp_path):
    repo = SQLiteRepository(tmp_path / "ring.db")
    ring = SecretRing(repo, tmp_path / "keys" / "master.key")
    ring.set("llm_api_key", "sk-private-value")
    assert ring.get("llm_api_key") == "sk-private-value"
    assert ring.names() == ["llm_api_key"]
    assert ring.resolve("@secret:llm_api_key") == "sk-private-value"
    assert ring.resolve("plain") == "plain"
    raw = (tmp_path / "ring.db").read_bytes()
    assert b"sk-private-value" not in raw
    assert ring.delete("llm_api_key") is True
    assert ring.get("llm_api_key") is None
    repo.close()


def test_settings_endpoint_uses_reference_not_plaintext(tmp_path):
    with make_client(tmp_path) as client:
        body = client.post("/api/settings", json={
            "llm_temperature": 0.42,
            "llm_api_key": "sk-super-secret",
        }).json()
        assert body["llm_api_key"] == "********"
        assert "sk-super-secret" not in str(body)
        state = client.app.state.ec
        assert state.settings.llm_temperature == 0.42
        assert state.gateway.settings.llm_api_key == "sk-super-secret"
        overlay = (tmp_path / "config.json").read_text(encoding="utf-8")
        assert "@secret:llm_api_key" in overlay
        assert "sk-super-secret" not in overlay
        assert b"sk-super-secret" not in (tmp_path / "ilour.db").read_bytes()
        assert "llm_api_key" in client.get("/api/secrets").json()["names"]


def test_hot_reload_reaches_all_runtime_components(tmp_path):
    with make_client(tmp_path) as client:
        client.post("/api/settings", json={"llm_temperature": 0.77,
                                            "llm_max_tokens": 2048})
        state = client.app.state.ec
        for component in (state.gateway, state.orchestrator, state.sessions,
                          state.asr, state.tts, state.vision, state.imagegen):
            assert component.settings.llm_temperature == 0.77
        assert state.gateway.settings.llm_max_tokens == 2048
        assert state.reload().llm_temperature == 0.77
        assert client.get("/api/settings").json()["llm_temperature"] == 0.77


def test_secret_ring_api_and_delete(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post("/api/secrets", json={
            "name": "bad name!", "value": "x",
        }).status_code == 400
        assert client.post("/api/secrets", json={
            "name": "llm_api_key", "value": "sk-via-ring",
        }).status_code == 200
        state = client.app.state.ec
        assert state.gateway.settings.llm_api_key == "sk-via-ring"
        assert client.delete("/api/secrets/llm_api_key").json()["removed"] is True
        assert state.gateway.settings.llm_api_key == ""
        assert client.get("/api/secrets").json()["names"] == []


def test_reload_restores_active_persona(tmp_path):
    card = {"id": "p1", "name": "小语", "system_prompt": "温柔"}
    with make_client(tmp_path) as client:
        client.post("/api/personas", json=card)
        client.post("/api/personas/p1/activate", json={})
        client.post("/api/worldbook", json={
            "persona_id": "p1", "keys": ["花"], "content": "喜欢向日葵",
        })
        client.post("/api/personas/p1/activate", json={})
        assert client.app.state.ec.context.persona.name == "小语"
        client.post("/api/settings", json={"llm_temperature": 0.5})
        client.post("/api/settings/reload", json={})
        ctx = client.app.state.ec.context
        assert ctx.persona.name == "小语"
        assert "向日葵" in ctx.worldbook.build_context("花")[0]
