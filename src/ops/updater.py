"""M16 signed updates with full backup and one-click rollback.

Package layout (zip): ``manifest.json`` + target files. The whole archive is
HMAC-SHA256 signed with a local key held in the secret ring; each file also has
a SHA256 digest in the manifest. Extraction is restricted to an allowlist and
rejects traversal. A complete backup is archived before any file is replaced.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZipFile

from src.security.secrets import SecretRing
from src.storage.repository import Repository

PREFIXES = (
    "src/", "docs/", "tools/", "tests/", "evals/",
)
EXACT_FILES = {
    "requirements.txt", "requirements.lock.txt", "README.md",
    "Dockerfile", "docker-compose.yml", ".env.example", "pyproject.toml",
    "LICENSE", "NOTICE.md", "THIRD_PARTY.md",
}
MANIFEST = "manifest.json"


class UpdateError(Exception):
    """Raised for signature, digest, path or extraction failures."""


def safe_relative(name: str) -> str:
    """Return a normalized allowlisted relative path or raise UpdateError."""
    rel = str(name).replace("\\", "/")
    if not rel or rel.startswith("/") or ":" in rel.split("/")[0]:
        raise UpdateError(f"非法路径：{name}")
    path = PurePosixPath(rel)
    if ".." in path.parts or "." in path.parts:
        raise UpdateError(f"非法路径：{name}")
    normalized = path.as_posix()
    if normalized not in EXACT_FILES and not any(
        normalized.startswith(prefix) for prefix in PREFIXES
    ):
        raise UpdateError(f"路径不在更新白名单内：{name}")
    return normalized


class UpdateManager:
    def __init__(self, root: str | Path, repo: Repository, secrets: SecretRing,
                 backup_dir: str | Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.repo = repo
        self.secrets = secrets
        self.backup_dir = Path(backup_dir) if backup_dir else self.root / "data" / "backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    # --- keys and backup ---------------------------------------------------
    def _key(self) -> bytes:
        key = self.secrets.get("update_hmac")
        if not key:
            raise UpdateError("未配置更新签名密钥")
        return key.encode("utf-8")

    def sign(self, package_path: str | Path) -> str:
        """Produce the HMAC signature for a prepared package (helper for CI)."""
        digest = hmac.new(self._key(), Path(package_path).read_bytes(), hashlib.sha256)
        return digest.hexdigest()

    def create_backup(self, *, include_data: bool = False) -> Path:
        """Archive all allowlisted source files, optionally with local data.

        Update confirmations use the source-only form so rollback never
        overwrites conversation data; the CLI backup uses ``include_data``.
        """
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        prefix = "full" if include_data else "backup"
        target = self.backup_dir / f"{prefix}-{stamp}.zip"
        with ZipFile(target, "w") as archive:
            for path in sorted(self.root.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(self.root).as_posix()
                if rel in EXACT_FILES or any(rel.startswith(p) for p in PREFIXES):
                    archive.write(path, rel)
                elif (include_data and rel.startswith("data/")
                      and not rel.startswith("data/backups/")):
                    archive.write(path, rel)
        self.repo.put_config("update.last_backup", str(target))
        return target

    def backup_full(self) -> Path:
        return self.create_backup(include_data=True)

    # --- verification ------------------------------------------------------
    def verify(self, package_path: str | Path, signature_path: str | Path) -> dict[str, Any]:
        package = Path(package_path)
        signature_file = Path(signature_path)
        if not package.exists() or not signature_file.exists():
            raise UpdateError("更新包或签名文件不存在")
        expected = hmac.new(self._key(), package.read_bytes(), hashlib.sha256).hexdigest()
        supplied = signature_file.read_text(encoding="utf-8").strip()
        if not hmac.compare_digest(expected, supplied):
            raise UpdateError("签名校验失败")
        with ZipFile(package) as archive:
            if MANIFEST not in archive.namelist():
                raise UpdateError("缺少 manifest.json")
            try:
                manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise UpdateError("manifest 解析失败") from exc
            files = manifest.get("files", {})
            if not isinstance(files, dict) or not files:
                raise UpdateError("manifest 未列出文件")
            for raw_name, digest in files.items():
                rel = safe_relative(raw_name)
                if rel not in archive.namelist():
                    raise UpdateError(f"更新包缺少文件：{rel}")
                actual = hashlib.sha256(archive.read(rel)).hexdigest()
                if not hmac.compare_digest(str(digest), actual):
                    raise UpdateError(f"文件校验失败：{rel}")
        return {
            "available": True,
            "version": str(manifest.get("version", "")),
            "announcement": str(manifest.get("announcement", "")),
            "files": [safe_relative(name) for name in files],
        }

    # --- apply / rollback --------------------------------------------------
    def confirm(self, package_path: str | Path, signature_path: str | Path) -> dict[str, Any]:
        info = self.verify(package_path, signature_path)
        backup = self.create_backup()
        try:
            with ZipFile(package_path) as archive:
                for rel in info["files"]:
                    target = self.root / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temp = target.with_name(target.name + ".update-tmp")
                    temp.write_bytes(archive.read(rel))
                    os.replace(temp, target)
        except Exception as exc:
            self.rollback(str(backup))
            self.repo.append_audit("system", "update.failed", info["version"], "high",
                                   {"error": str(exc)})
            raise UpdateError(f"更新失败已回滚：{exc}") from exc
        self.repo.put_config("update.version", info["version"])
        self.repo.put_config("update.announcement", info["announcement"])
        self.repo.append_audit("system", "update.applied", info["version"], "info",
                               {"files": info["files"], "backup": str(backup)})
        return {**info, "backup": str(backup)}

    def rollback(self, backup_path: str | Path | None = None) -> dict[str, Any]:
        if backup_path is None:
            backup_path = self.repo.get_config("update.last_backup", "")
        if not backup_path or not Path(backup_path).exists():
            raise UpdateError("没有可用的备份")
        restored: list[str] = []
        with ZipFile(backup_path) as archive:
            for name in archive.namelist():
                raw = str(name).replace("\\", "/")
                # Local full backups may carry data; archives from elsewhere
                # still go through the strict update allowlist.
                if raw.startswith("data/") and "backups/" not in raw:
                    candidate = PurePosixPath(raw)
                    if candidate.is_absolute() or ".." in candidate.parts:
                        raise UpdateError(f"非法路径：{name}")
                    rel = raw
                else:
                    rel = safe_relative(name)
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.with_name(target.name + ".rollback-tmp")
                temp.write_bytes(archive.read(name))
                os.replace(temp, target)
                restored.append(rel)
        self.repo.append_audit("system", "update.rollback", str(backup_path), "high",
                               {"files": restored})
        return {"restored": restored, "backup": str(backup_path)}

    def status(self) -> dict[str, Any]:
        return {
            "version": self.repo.get_config("update.version", ""),
            "last_backup": self.repo.get_config("update.last_backup", ""),
            "announcement": self.repo.get_config("update.announcement", ""),
        }
