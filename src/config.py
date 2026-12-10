"""Configuration for Phase 1.

Environment variables use the ``EC_`` prefix. A JSON overlay written by the
control console is loaded from ``data/config.json`` at startup; environment
variables still take precedence for secrets.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "情感陪伴对话系统"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"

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

    queue_timeout: float = 8.0
    stop_word: str = "/stop"
    sentence_delimiters: str = "$"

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
        data["llm_api_key"] = "********" if data.get("llm_api_key") else ""
        return data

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
            updates = {k: v for k, v in payload.items() if k in allowed and k != "llm_api_key"}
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
        allowed = set(type(self).model_fields.keys()) - {"llm_api_key"}
        current.update({k: v for k, v in updates.items() if k in allowed})
        path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings().apply_overlay()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
