"""Canonical filesystem paths for iwatch-buddy.

All paths are under ``~/.iwatch-buddy`` by default but honour ``IWATCH_BUDDY_HOME`` for
testing. Nothing here touches the filesystem except ``ensure_home()``.
"""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """Return the iwatch-buddy home directory (``~/.iwatch-buddy`` by default)."""
    override = os.environ.get("IWATCH_BUDDY_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".iwatch-buddy"


def ensure_home() -> Path:
    """Create the home directory (mode 0700) if needed and return it."""
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    try:
        h.chmod(0o700)
    except PermissionError:
        # Best-effort; don't explode on exotic filesystems.
        pass
    return h


def config_path() -> Path:
    return home() / "config.toml"


def state_path() -> Path:
    return home() / "state.json"


def socket_path() -> Path:
    # Unix socket paths are limited to ~104 chars on macOS. Long temp dirs (as
    # used by pytest) overflow, so we allow an explicit override.
    override = os.environ.get("IWATCH_BUDDY_SOCKET")
    if override:
        return Path(override).expanduser()
    return home() / "daemon.sock"


def pid_path() -> Path:
    return home() / "daemon.pid"


def log_path() -> Path:
    return home() / "daemon.log"
