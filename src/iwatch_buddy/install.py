"""install-hook / uninstall-hook: edit a Claude-Code-style settings.json.

The CLI tool being modified is identified by ``--path``. We touch only the
``hooks.PermissionRequest`` array and leave every other key intact. A ``.bak``
copy is written before any mutation.
"""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

from iwatch_buddy import state


HOOK_TIMEOUT_S_IN_SETTINGS = 30  # REFERENCE is "seconds"; well under 600 s default.


def hook_command_for(tool: str) -> str:
    """The ``command`` string we write into settings.json.

    Using ``sys.executable -m iwatch_buddy hook --tool X`` is robust across pipx /
    venv / system-python installs: whatever interpreter installed iwatch-buddy
    will be the one Claude Code invokes.
    """
    python = shlex.quote(sys.executable)
    return f"{python} -m iwatch_buddy hook --tool {shlex.quote(tool)}"


def _load_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError as e:
        raise SystemExit(f"settings.json is not valid JSON: {e}")


def _save_settings(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _is_our_hook(h: dict[str, Any], tool: str) -> bool:
    if h.get("type") != "command":
        return False
    cmd = h.get("command", "")
    # Be loose: match by the module + tool arg, regardless of which python path
    # was used. Survives re-installs into a different venv.
    return "-m iwatch_buddy hook" in cmd and f"--tool {shlex.quote(tool)}" in cmd


def install_hook(tool: str, config_path: str | Path) -> str:
    """Idempotently install our PermissionRequest hook; returns status message."""
    path = Path(config_path).expanduser()
    data = _load_settings(path)

    if path.exists():
        backup = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, backup)

    hooks = data.setdefault("hooks", {})
    pr = hooks.setdefault("PermissionRequest", [])

    # Check idempotency: already installed?
    for entry in pr:
        for h in entry.get("hooks", []):
            if _is_our_hook(h, tool):
                state.add_hook(tool, str(path))
                return f"hook already installed for '{tool}' in {path} (no change)"

    pr.append({
        "matcher": "*",
        "hooks": [{
            "type": "command",
            "command": hook_command_for(tool),
            "timeout": HOOK_TIMEOUT_S_IN_SETTINGS,
        }],
    })

    _save_settings(path, data)
    state.add_hook(tool, str(path))
    return f"installed hook for '{tool}' in {path}"


def uninstall_hook(tool: str, config_path: str | Path | None = None) -> str:
    """Remove our hook. ``config_path`` defaults to what state.json recorded."""
    if config_path is None:
        recorded = state.find_hook(tool)
        if recorded is None:
            return f"no installed hook recorded for '{tool}'"
        path = Path(recorded.path)
    else:
        path = Path(config_path).expanduser()

    if not path.exists():
        state.remove_hook(tool)
        return f"settings file {path} not found; cleared state only"

    data = _load_settings(path)
    pr = data.get("hooks", {}).get("PermissionRequest", [])
    new_pr: list[dict[str, Any]] = []
    removed_any = False
    for entry in pr:
        kept_hooks = [h for h in entry.get("hooks", []) if not _is_our_hook(h, tool)]
        if len(kept_hooks) != len(entry.get("hooks", [])):
            removed_any = True
        if kept_hooks:
            new_entry = {**entry, "hooks": kept_hooks}
            new_pr.append(new_entry)
        # If the entry had ONLY our hook we drop the whole entry (matcher+all).

    if removed_any:
        data.setdefault("hooks", {})["PermissionRequest"] = new_pr
        # Also prune empty PermissionRequest / hooks keys to keep files tidy.
        if not new_pr:
            del data["hooks"]["PermissionRequest"]
        if not data.get("hooks"):
            data.pop("hooks", None)
        _save_settings(path, data)

    state.remove_hook(tool)
    return (
        f"uninstalled hook for '{tool}' from {path}"
        if removed_any
        else f"no iwatch-buddy hook found in {path}; cleared state only"
    )
