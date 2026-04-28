"""Read/write ``~/.iwatch-buddy/state.json``.

State tracks installed hooks (tool-name → settings.json path). The file format
is JSON so external scripts can inspect it without TOML tooling.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from iwatch_buddy import paths


@dataclass
class InstalledHook:
    tool: str
    path: str
    installed_at: str  # ISO-8601 UTC

    @classmethod
    def now(cls, tool: str, path: str) -> "InstalledHook":
        return cls(
            tool=tool,
            path=path,
            installed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )


@dataclass
class State:
    installed_hooks: list[InstalledHook] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"installed_hooks": [asdict(h) for h in self.installed_hooks]}


def load(path: Path | None = None) -> State:
    p = path or paths.state_path()
    if not p.exists():
        return State()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        # Corrupt state file: return empty rather than exploding.
        return State()
    hooks = [
        InstalledHook(
            tool=str(h.get("tool", "")),
            path=str(h.get("path", "")),
            installed_at=str(h.get("installed_at", "")),
        )
        for h in raw.get("installed_hooks", [])
        if h.get("tool") and h.get("path")
    ]
    return State(installed_hooks=hooks)


def save(state: State, path: Path | None = None) -> None:
    p = path or paths.state_path()
    paths.ensure_home()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state.to_dict(), indent=2) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except PermissionError:
        pass
    tmp.replace(p)


def add_hook(tool: str, config_path: str, path: Path | None = None) -> State:
    state = load(path)
    # Replace if already present.
    state.installed_hooks = [h for h in state.installed_hooks if h.tool != tool]
    state.installed_hooks.append(InstalledHook.now(tool, config_path))
    save(state, path)
    return state


def remove_hook(tool: str, path: Path | None = None) -> tuple[State, InstalledHook | None]:
    state = load(path)
    removed = None
    kept: list[InstalledHook] = []
    for h in state.installed_hooks:
        if h.tool == tool and removed is None:
            removed = h
        else:
            kept.append(h)
    state.installed_hooks = kept
    save(state, path)
    return state, removed


def find_hook(tool: str, path: Path | None = None) -> InstalledHook | None:
    for h in load(path).installed_hooks:
        if h.tool == tool:
            return h
    return None
