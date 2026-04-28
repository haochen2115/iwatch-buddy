"""Read/write ``~/.iwatch-buddy/config.toml``.

Minimal schema: ntfy server + two topic names (prompt / response). See
``ntfy.py`` for why the two topics are separate.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore

import tomli_w

from iwatch_buddy import paths


DEFAULT_SERVER = "https://ntfy.sh"


@dataclass
class NtfyConfig:
    server: str = DEFAULT_SERVER
    prompt_topic: str = ""
    response_topic: str = ""


@dataclass
class Config:
    ntfy: NtfyConfig = field(default_factory=NtfyConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load(path: Path | None = None) -> Config:
    """Load config; return defaults if missing. Never writes."""
    p = path or paths.config_path()
    if not p.exists():
        return Config()
    with p.open("rb") as f:
        raw = tomllib.load(f)
    cfg = Config()
    if "ntfy" in raw:
        n = raw["ntfy"]
        cfg.ntfy = NtfyConfig(
            server=str(n.get("server", DEFAULT_SERVER)),
            prompt_topic=str(n.get("prompt_topic", "")),
            response_topic=str(n.get("response_topic", "")),
        )
    return cfg


def save(cfg: Config, path: Path | None = None) -> None:
    """Write atomically with mode 0600."""
    p = path or paths.config_path()
    paths.ensure_home()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_bytes(tomli_w.dumps(cfg.to_dict()).encode("utf-8"))
    try:
        tmp.chmod(0o600)
    except PermissionError:
        pass
    tmp.replace(p)
