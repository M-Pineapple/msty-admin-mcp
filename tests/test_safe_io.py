"""Unit tests for src/safe_io.py short-write looping, empty writes, permissions, and symlinks."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from src.safe_io import secure_create, secure_write


def _install_chunked_write(monkeypatch, chunk_size: int = 5) -> list[int]:
    """Patch os.write to write at most ``chunk_size`` bytes per call for non-stdio fds."""
    real_write = os.write
    sizes: list[int] = []

    def short_write(fd: int, data) -> int:
        if fd <= 2:
            return real_write(fd, data)
        chunk = bytes(data[:chunk_size])
        written = real_write(fd, chunk)
        sizes.append(written)
        return written

    monkeypatch.setattr(os, "write", short_write)
    return sizes


def test_secure_write_loops_on_short_writes_for_str_and_bytes(monkeypatch, tmp_path: Path):
    sizes = _install_chunked_write(monkeypatch, chunk_size=5)

    str_target = tmp_path / "sub" / "text.txt"
    text = "abcdefghijklmnopqrstuvwxyz0123456789"
    secure_write(str_target, text)
    assert str_target.read_text(encoding="utf-8") == text
    assert stat.S_IMODE(str_target.stat().st_mode) == 0o600
    assert len(sizes) > 1
    assert max(sizes) <= 5

    sizes.clear()
    bin_target = tmp_path / "sub" / "blob.bin"
    payload = bytes(range(64))
    secure_write(bin_target, payload)
    assert bin_target.read_bytes() == payload
    assert stat.S_IMODE(bin_target.stat().st_mode) == 0o600
    assert len(sizes) > 1
    assert max(sizes) <= 5


def test_secure_create_loops_on_short_writes_and_refuses_existing(monkeypatch, tmp_path: Path):
    sizes = _install_chunked_write(monkeypatch, chunk_size=5)

    target = tmp_path / "created.txt"
    text = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    secure_create(target, text)
    assert target.read_text(encoding="utf-8") == text
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert len(sizes) > 1
    assert max(sizes) <= 5

    with pytest.raises(FileExistsError):
        secure_create(target, "overwrite")
    assert target.read_text(encoding="utf-8") == text


@pytest.mark.parametrize("writer", [secure_write, secure_create])
@pytest.mark.parametrize("payload", ["", b""])
def test_empty_payload_writes_cleanly(tmp_path: Path, writer, payload):
    name = "empty_str" if isinstance(payload, str) else "empty_bytes"
    target = tmp_path / f"{writer.__name__}_{name}"
    writer(target, payload)
    assert target.read_bytes() == b""
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.parametrize("writer", [secure_write, secure_create])
def test_zero_byte_write_raises_oserror(monkeypatch, tmp_path: Path, writer):
    real_write = os.write

    def zero_write(fd: int, data) -> int:
        if fd <= 2:
            return real_write(fd, data)
        return 0

    monkeypatch.setattr(os, "write", zero_write)
    target = tmp_path / f"{writer.__name__}_zero.txt"
    with pytest.raises(OSError, match="0 bytes"):
        writer(target, b"non-empty")


@pytest.mark.parametrize("writer", [secure_write, secure_create])
def test_refuses_symlink_without_modifying_target(tmp_path: Path, writer):
    real_target = tmp_path / "real.txt"
    real_target.write_text("original", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(real_target)

    with pytest.raises(OSError) as exc_info:
        writer(link, "tampered")
    if writer is secure_write:
        assert exc_info.value.errno in (errno.ELOOP, errno.EEXIST)
    else:
        assert exc_info.value.errno in (errno.EEXIST, errno.ELOOP)
    assert real_target.read_text(encoding="utf-8") == "original"
