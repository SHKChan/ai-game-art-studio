"""``layered_character``: a base-body source used by a generator (the Character Kit dresses the Craftpix base).
It has no importable items; the source only has to be mounted for the generators that require it."""
from __future__ import annotations

from pathlib import Path

NAME = "layered_character"


def available(root: Path, config: dict) -> bool:
    return all((root / s / "PNG").is_dir() for s in config.get("sexes", ["male", "female"]))


def items(root: Path, options: dict, config: dict) -> list[dict]:
    return []


def load(item: dict, root: Path, options: dict, config: dict) -> dict:
    raise ValueError("layered_character sources have no importable items")
