"""S5.5 acceptance: signed update, full backup and one-click rollback."""

from __future__ import annotations

import hashlib
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.ops import UpdateError, UpdateManager
from src.security.secrets import SecretRing
from src.storage.repository import SQLiteRepository


@pytest.fixture
def manager(tmp_path):
    root = tmp_path / "app"
    (root / "src").mkdir(parents=True)
    (root / "src" / "demo.py").write_text("ORIGINAL = 1\n", encoding="utf-8")
    repo = SQLiteRepository(tmp_path / "state.db")
    ring = SecretRing(repo, tmp_path / "keys" / "master.key")
    ring.set("update_hmac", "unit-test-key")
    yield UpdateManager(root, repo, ring, backup_dir=tmp_path / "backups"), root
    repo.close()


def make_package(manager, root, tmp_path, *, files=None, version="v2"):
    files = files or {"src/demo.py": "UPDATED = 2\n"}
    package = tmp_path / "update.zip"
    with ZipFile(package, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
        manifest = {
            "version": version,
            "announcement": "稳定性改进",
            "files": {name: hashlib.sha256(content.encode("utf-8")).hexdigest()
                      for name, content in files.items()},
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    sig = tmp_path / "update.zip.sig"
    sig.write_text(manager.sign(package), encoding="utf-8")
    return package, sig


def test_verify_confirm_and_rollback(manager, tmp_path):
    updater, root = manager
    package, sig = make_package(updater, root, tmp_path)
    info = updater.verify(package, sig)
    assert info["version"] == "v2" and info["files"] == ["src/demo.py"]
    applied = updater.confirm(package, sig)
    assert (root / "src" / "demo.py").read_text(encoding="utf-8") == "UPDATED = 2\n"
    assert applied["backup"] and updater.status()["version"] == "v2"
    assert updater.status()["announcement"] == "稳定性改进"
    (root / "src" / "demo.py").write_text("BROKEN = 3\n", encoding="utf-8")
    result = updater.rollback()
    assert result["restored"] == ["src/demo.py"]
    assert (root / "src" / "demo.py").read_text(encoding="utf-8") == "ORIGINAL = 1\n"


def test_bad_signature_and_digest_rejected(manager, tmp_path):
    updater, root = manager
    package, sig = make_package(updater, root, tmp_path)
    sig.write_text("0" * 64, encoding="utf-8")
    with pytest.raises(UpdateError, match="签名"):
        updater.verify(package, sig)
    sig.write_text(updater.sign(package), encoding="utf-8")
    package, sig = make_package(updater, root, tmp_path)
    with ZipFile(package, "a") as archive:
        archive.writestr("src/demo.py", "tampered")
    sig.write_text(updater.sign(package), encoding="utf-8")
    with pytest.raises(UpdateError, match="校验"):
        updater.verify(package, sig)


def test_traversal_and_outside_allowlist_rejected(manager, tmp_path):
    updater, root = manager
    package, sig = make_package(updater, root, tmp_path, files={"../escape.txt": "bad"})
    with pytest.raises(UpdateError):
        updater.verify(package, sig)
    package, sig = make_package(updater, root, tmp_path, files={"data/secret.txt": "bad"})
    with pytest.raises(UpdateError, match="白名单"):
        updater.verify(package, sig)


def test_failed_update_rolls_back(manager, tmp_path, monkeypatch):
    import os

    import src.ops.updater as updater_module

    updater, root = manager
    package, sig = make_package(updater, root, tmp_path)
    original_replace = os.replace
    failed = []

    def broken_replace(src, dst):
        if str(dst).endswith("demo.py") and not failed:
            failed.append(dst)
            raise OSError("simulated write failure")
        return original_replace(src, dst)

    monkeypatch.setattr(updater_module.os, "replace", broken_replace)
    with pytest.raises(UpdateError, match="回滚"):
        updater.confirm(package, sig)
    assert (root / "src" / "demo.py").read_text(encoding="utf-8") == "ORIGINAL = 1\n"


def test_full_backup_includes_local_data(manager, tmp_path):
    updater, root = manager
    data_dir = root / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "state.txt").write_text("LOCAL DATA", encoding="utf-8")
    target = updater.backup_full()
    with ZipFile(target) as archive:
        assert "src/demo.py" in archive.namelist()
        assert "data/state.txt" in archive.namelist()
    (data_dir / "state.txt").write_text("CHANGED", encoding="utf-8")
    updater.rollback(str(target))
    assert (data_dir / "state.txt").read_text(encoding="utf-8") == "LOCAL DATA"


def test_update_api_endpoints(manager, tmp_path):
    updater, root = manager
    package, sig = make_package(updater, root, tmp_path)
    settings = Settings(data_dir=str(tmp_path / "api"),
                        db_path=str(tmp_path / "api" / "ilour.db"),
                        media_dir=str(tmp_path / "api" / "media"))
    with TestClient(create_app(settings)) as client:
        state = client.app.state.ec
        state.updater = updater
        assert client.get("/api/update/status").json()["version"] == ""
        check = client.post("/api/update/check", json={
            "package_path": str(package), "signature_path": str(sig),
        })
        assert check.json()["available"] is True
        assert client.post("/api/update/confirm", json={
            "package_path": str(package), "signature_path": str(sig),
        }).status_code == 200
        assert client.get("/api/update/status").json()["version"] == "v2"
        assert client.post("/api/update/rollback", json={}).status_code == 200
        assert client.post("/api/update/check", json={}).status_code == 400
