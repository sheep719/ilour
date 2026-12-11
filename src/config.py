"""Configuration for Phase 1.

Environment variables use the ``EC_`` prefix. A JSON overlay written by the
control console is loaded from ``data/config.json`` at startup; environment
variables still take precedence for secrets.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "情感陪伴对话系统"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"

    # M16 observability: local ring always on; OTLP export only when configured.
    trace_enabled: bool = True
    otel_endpoint: str = ""
    otel_headers_json: str = ""

    # M16 signed updates: package paths and local backup location.
    update_package: str = ""
    update_signature: str = ""
    backup_dir: str = "./data/backups"

    llm_mode: Literal["api", "local", "auto"] = "auto"

    llm_api_base: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_api_model: str = "deepseek-chat"

    llm_local_base: str = "http://127.0.0.1:8001/v1"
    llm_local_model: str = "Qwen/Qwen2.5-7B-Instruct"

    llm_temperature: float = 0.8
    llm_max_tokens: int = 1024
    retry_limit: int = 3
    request_timeout: float = 60.0

    # Generic webhook adapter (S3.8): empty secret = disabled.
    generic_adapter_secret: str = ""
    generic_outbound_url: str = ""

    # Web search (S3.5): proxy for DuckDuckGo backend; empty = use env vars.
    search_proxy: str = ""

    # Media services (Phase 4): OpenAI-compatible endpoints.
    # An empty base URL disables that service; keys fall back to llm_api_key.
    asr_base: str = ""
    asr_model: str = "FunAudioLLM/SenseVoiceSmall"
    asr_key: str = ""

    tts_base: str = ""
    tts_model: str = "FunAudioLLM/CosyVoice2-0.5B"
    tts_voice: str = ""
    tts_key: str = ""

    vision_base: str = ""
    vision_model: str = "qwen-vl-max"
    vision_key: str = ""

    imagegen_base: str = ""
    imagegen_model: str = ""
    imagegen_key: str = ""

    media_dir: str = "./data/media"
    media_retention_hours: int = 72
    media_max_bytes: int = 20971520  # 20 MB

    queue_timeout: float = 8.0
    stop_word: str = "/stop"
    sentence_delimiters: str = "$"

    # M13 crisis intervention (S6.1-S6.2). Rules + local classifier are always
    # on; optional LLM review re-checks only LOW/MEDIUM assessments.
    crisis_llm_review: bool = False
    crisis_hotline: str = (
        "全国 24 小时心理援助热线 12356；北京心理危机研究与干预中心 010-82951332"
    )
    crisis_notify_admin: bool = False
    crisis_admin_webhook: str = ""  # optional, may embed a token -> secret field

    # M13 privacy (S6.4): conversation retention window in days.
    privacy_days: int = 90

    # S6.5 rate limits (requests per window).
    ratelimit_per_user: int = 30
    ratelimit_per_tenant: int = 200
    ratelimit_global: int = 1000
    ratelimit_window: float = 60.0

    data_dir: str = "./data"
    db_path: str = "./data/ilour.db"
    system_prompt: str = (
        "你是一位温柔、耐心且善于倾听的陪伴者。用自然、口语化的中文回复，"
        "像朋友一样说话。每次回复控制在 1 到 4 句话，不要在回复里输出动作描写或括号注释。"
    )

    model_config = SettingsConfigDict(
        env_prefix="EC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def overlay_path(self) -> Path:
        return Path(self.data_dir) / "config.json"

    def public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        for secret_field in type(self).SECRET_FIELDS:
            data[secret_field] = "********" if data.get(secret_field) else ""
        return data

    SECRET_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "llm_api_key", "asr_key", "tts_key", "vision_key", "imagegen_key",
        "generic_adapter_secret", "update_hmac_key", "crisis_admin_webhook",
    })

    update_hmac_key: str = ""
    SECRET_REF_KEY: ClassVar[str] = "__secret_refs__"

    def secret_refs(self) -> dict[str, str]:
        """Read ``@secret:`` references kept in the overlay file."""
        path = self.overlay_path
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        refs = payload.get(type(self).SECRET_REF_KEY) if isinstance(payload, dict) else None
        return dict(refs) if isinstance(refs, dict) else {}

    def apply_overlay(self) -> "Settings":
        path = self.overlay_path
        if not path.exists():
            return self
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self
        if isinstance(payload, dict):
            allowed = type(self).model_fields.keys()
            updates = {k: v for k, v in payload.items()
                       if k in allowed and k not in self.SECRET_FIELDS}
            # References are configuration, not secrets: they are safe on disk.
            for field, ref in self.secret_refs().items():
                if field in allowed and isinstance(ref, str) and ref.startswith("@secret:"):
                    updates[field] = ref
            if updates:
                return self.model_copy(update=updates)
        return self

    def save_overlay(self, updates: dict[str, Any]) -> None:
        path = self.overlay_path
        path.parent.mkdir(parents=True, exist_ok=True)
        current: dict[str, Any] = {}
        if path.exists():
            try:
                current = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = {}
        allowed = set(type(self).model_fields.keys()) - set(self.SECRET_FIELDS)
        current.update({k: v for k, v in updates.items() if k in allowed})
        if type(self).SECRET_REF_KEY in updates:
            refs = updates[type(self).SECRET_REF_KEY]
            if isinstance(refs, dict):
                current[type(self).SECRET_REF_KEY] = {
                    k: v for k, v in refs.items()
                    if k in self.SECRET_FIELDS and isinstance(v, str)
                    and v.startswith("@secret:")
                }
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")

    def resolve_secrets(self, ring: Any) -> "Settings":
        """Turn in-memory ``@secret:`` references into decrypted values."""
        updates: dict[str, Any] = {}
        for field in type(self).SECRET_FIELDS:
            value = getattr(self, field)
            if isinstance(value, str) and value.startswith("@secret:"):
                updates[field] = ring.resolve(value)
        return self.model_copy(update=updates) if updates else self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings().apply_overlay()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
