"""Fernet-backed secret ring (M13/S5.2).

Secrets are stored encrypted in the repository; the master key lives in a
local file outside version control with owner-only permissions. Configuration
files keep only ``@secret:<name>`` references, never plaintext values.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from src.storage.repository import Repository

_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
REF_PREFIX = "@secret:"


class SecretRing:
    def __init__(self, repo: Repository, key_path: str | Path) -> None:
        self.repo = repo
        self.key_path = Path(key_path)
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        if self.key_path.exists():
            key = self.key_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            self.key_path.write_bytes(key)
        try:
            os.chmod(self.key_path, 0o600)
        except OSError:
            pass  # Windows may not honour POSIX modes; the file stays local.
        self._fernet = Fernet(key)

    def set(self, name: str, value: str) -> None:
        if not _NAME_RE.match(name):
            raise ValueError("密钥名称只能包含字母、数字、下划线、点和连字符")
        self.repo.put_secret(name, self._fernet.encrypt(value.encode("utf-8")))

    def get(self, name: str) -> str | None:
        blob = self.repo.get_secret(name)
        if blob is None:
            return None
        try:
            return self._fernet.decrypt(blob).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError):
            return None

    def names(self) -> list[str]:
        return self.repo.list_secret_names()

    def delete(self, name: str) -> bool:
        return self.repo.delete_secret(name)

    def resolve(self, value: str) -> str:
        """Replace a ``@secret:name`` reference with its decrypted value."""
        if not isinstance(value, str) or not value.startswith(REF_PREFIX):
            return value
        return self.get(value[len(REF_PREFIX):]) or ""
