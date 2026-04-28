"""The ``iwatch-buddy hook`` subcommand.

Invoked as a subprocess by Claude Code each time a ``PermissionRequest`` fires.
Reads the event JSON from stdin, connects to the daemon over the UDS, waits up
to ~25 s for a decision from the Apple Watch, and prints a ``hookSpecificOutput``
JSON to stdout. Any error → exit 0 with empty stdout (→ Claude Code shows its
own dialog). We never exit with code 2 because that would deny the tool call.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from iwatch_buddy import paths

HOOK_TIMEOUT_S = 25.0  # < settings.json timeout (30 s)


def _read_stdin() -> dict[str, Any] | None:
    try:
        raw = sys.stdin.read()
    except Exception:  # noqa: BLE001
        return None
    if not raw.strip():
        return None
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _tool_hint(event: dict[str, Any]) -> str:
    """Pick a human-friendly one-liner from the tool_input to show on the Watch."""
    ti = event.get("tool_input") or {}
    if isinstance(ti, dict):
        for key in ("command", "file_path", "path", "url", "description", "pattern"):
            v = ti.get(key)
            if isinstance(v, str) and v:
                return v[:200]
        # Fall back to a compact JSON dump.
        try:
            return json.dumps(ti, ensure_ascii=False)[:200]
        except Exception:  # noqa: BLE001
            return ""
    return ""


def _emit_allow(message: str = "Approved via Apple Watch") -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow", "message": message},
        }
    }
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()


def _emit_deny(message: str = "Denied via Apple Watch") -> None:
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "deny", "message": message},
        }
    }
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()


async def _ask_daemon(tool: str, hint: str) -> dict[str, Any] | None:
    """Round-trip one prompt through the daemon. ``None`` = fall through."""
    sock_path = str(paths.socket_path())
    try:
        reader, writer = await asyncio.open_unix_connection(sock_path)
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        return None
    try:
        req = {"op": "prompt", "tool": tool, "hint": hint}
        writer.write((json.dumps(req) + "\n").encode("utf-8"))
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=HOOK_TIMEOUT_S)
        if not line:
            return None
        try:
            resp = json.loads(line.decode("utf-8"))
        except json.JSONDecodeError:
            return None
        if not isinstance(resp, dict) or resp.get("op") != "decision":
            return None
        behavior = resp.get("behavior")
        if behavior in ("allow", "deny"):
            return {"behavior": behavior}
        return None
    except (asyncio.TimeoutError, OSError):
        return None
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass


def run_hook() -> int:
    """Entry point for ``iwatch-buddy hook`` (wired in cli.py).

    Always returns 0. Uses plain stdout (no prints to stderr on the happy path)
    so Claude Code sees a clean channel.
    """
    event = _read_stdin()
    if not event or event.get("hook_event_name") != "PermissionRequest":
        return 0  # fall-through (bad input)

    tool = str(event.get("tool_name") or "tool")
    hint = _tool_hint(event)

    try:
        result = asyncio.run(_ask_daemon(tool, hint))
    except Exception:  # noqa: BLE001
        return 0

    if result is None:
        return 0  # fall-through
    if result["behavior"] == "allow":
        _emit_allow()
    else:
        _emit_deny()
    return 0
