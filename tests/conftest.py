"""Pytest configuration for iwatch-buddy tests."""

import os
from pathlib import Path

import pytest


@pytest.fixture
def tmp_home_env(tmp_path: Path, monkeypatch):
    """Set up temporary home directory for tests."""
    h = tmp_path / ".iwatch-buddy"
    monkeypatch.setenv("IWATCH_BUDDY_HOME", str(h))
    # UDS paths have a ~104-char ceiling on macOS; pytest's tmp_path easily
    # exceeds it. Put the socket somewhere short.
    import uuid as _uuid
    sock = Path(f"/tmp/ib-{_uuid.uuid4().hex[:8]}.sock")
    monkeypatch.setenv("IWATCH_BUDDY_SOCKET", str(sock))
    yield h
    sock.unlink(missing_ok=True)
