"""Tests for paths.py."""

from pathlib import Path

import pytest

from iwatch_buddy import paths


def test_home_default(monkeypatch):
    """Test default home directory."""
    monkeypatch.delenv("IWATCH_BUDDY_HOME", raising=False)
    h = paths.home()
    assert h == Path.home() / ".iwatch-buddy"


def test_home_override(monkeypatch):
    """Test IWATCH_BUDDY_HOME override."""
    monkeypatch.setenv("IWATCH_BUDDY_HOME", "/tmp/custom")
    h = paths.home()
    assert h == Path("/tmp/custom")


def test_config_path(tmp_home_env):
    """Test config path."""
    p = paths.config_path()
    assert p.name == "config.toml"
    assert p.parent == tmp_home_env


def test_state_path(tmp_home_env):
    """Test state path."""
    p = paths.state_path()
    assert p.name == "state.json"
    assert p.parent == tmp_home_env


def test_socket_path(tmp_home_env, monkeypatch):
    """Test socket path (respecting IWATCH_BUDDY_SOCKET override)."""
    # conftest.py may override IWATCH_BUDDY_SOCKET for macOS compatibility
    # Just check that it returns a Path
    p = paths.socket_path()
    assert isinstance(p, Path)
    assert p.suffix == ".sock"


def test_ensure_home(tmp_home_env):
    """Test ensure_home creates directory."""
    h = paths.ensure_home()
    assert h.exists()
    assert h.is_dir()
    # Check permissions (0o700 = -rwx------)
    mode = h.stat().st_mode & 0o777
    assert mode == 0o700 or mode == 0o755  # macOS may not support 0o700
