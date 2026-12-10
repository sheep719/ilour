"""Tests for the media store (S4.6)."""

from __future__ import annotations

import time

import pytest

from src.media.store import ALLOWED_SUFFIXES, MediaStore


def test_sanitize_kills_traversal_and_separators():
    assert MediaStore.sanitize_name("../../etc/passwd.png") == "passwd.png" or \
        ".." not in MediaStore.sanitize_name("../../etc/passwd.png")
    assert ".." not in MediaStore.sanitize_name("a\\..\\..\\b.png")
    assert "/" not in MediaStore.sanitize_name("a/b/c.png")
    name = MediaStore.sanitize_name("我的 照片!.png")
    assert name.endswith(".png") and "/" not in name and ".." not in name
    assert MediaStore.sanitize_name("///") == "media"  # degenerate name


def test_extension_allowlist():
    store = MediaStore("nowhere")
    with pytest.raises(ValueError):
        store.save("evil.exe", b"MZ")
    with pytest.raises(ValueError):
        store.save("noext", b"data")
    assert ".png" in ALLOWED_SUFFIXES and ".mp3" in ALLOWED_SUFFIXES


def test_size_limit_and_empty_rejected(tmp_path):
    store = MediaStore(tmp_path / "m", max_bytes=100)
    with pytest.raises(ValueError):
        store.save("big.png", b"x" * 101)
    with pytest.raises(ValueError):
        store.save("empty.png", b"")


def test_save_and_list_roundtrip(tmp_path):
    store = MediaStore(tmp_path / "m")
    rec = store.save("cat.png", b"\x89PNGfake")
    assert rec.mime == "image/png"
    assert (tmp_path / "m" / "cat.png").read_bytes() == b"\x89PNGfake"
    items = store.list()
    assert len(items) == 1 and items[0]["name"] == "cat.png"


def test_collision_does_not_overwrite(tmp_path):
    store = MediaStore(tmp_path / "m")
    store.save("cat.png", b"first")
    rec = store.save("cat.png", b"second")
    assert rec.name != "cat.png"
    assert (tmp_path / "m" / "cat.png").read_bytes() == b"first"


def test_prune_by_retention(tmp_path):
    store = MediaStore(tmp_path / "m", retention_hours=1)
    store.root.mkdir(parents=True)
    old = tmp_path / "m" / "old.png"
    new = tmp_path / "m" / "new.png"
    old.write_bytes(b"o")
    new.write_bytes(b"n")
    past = time.time() - 2 * 3600
    import os

    os.utime(old, (past, past))
    removed = store.prune(now=time.time())
    assert removed == 1
    assert not old.exists() and new.exists()
