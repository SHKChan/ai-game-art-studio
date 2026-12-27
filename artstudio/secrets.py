"""API keys for custom connections and downloads.

Keys live in one JSON file in the user's profile (never in the repo, the workspace, its backups, job files or
``studio.config.json``) and are never sent back to the browser or to agents: callers only learn whether a key is set
and its last four characters. The file is plain text readable by the OS user only (like ``~/.aws/credentials``);
people who prefer it can store the NAME of an environment variable in the connection instead (``key_env``).

Location: ``ARTSTUDIO_SECRETS`` > ``%APPDATA%/ai-game-art-studio/secrets.json`` > ``~/.config/ai-game-art-studio/secrets.json``.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from .util import StudioError, read_json, write_json

_LOCK = threading.Lock()


def secrets_path() -> Path:
    env = os.environ.get("ARTSTUDIO_SECRETS", "").strip()
    if env:
        return Path(env)
    base = os.environ.get("APPDATA") if os.name == "nt" else os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "ai-game-art-studio" / "secrets.json"


def _load() -> dict:
    p = secrets_path()
    try:
        d = read_json(p) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def get_secret(name: str) -> str:
    v = _load().get(name)
    return v if isinstance(v, str) else ""


def set_secret(name: str, value: str) -> None:
    """Store a key (an empty value removes it)."""
    value = str(value or "").strip()
    if any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise StudioError("The API key contains characters a key cannot have (line breaks, spaces around it or "
                          "non-ASCII text)", code="bad_key")
    with _LOCK:
        d = _load()
        if value:
            d[name] = value
        else:
            d.pop(name, None)
        p = secrets_path()
        write_json(p, d)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass


def hint(name: str) -> str | None:
    """'…abcd' when a key is stored, else None."""
    v = get_secret(name)
    return None if not v else "…" + v[-4:] if len(v) > 8 else "…"
