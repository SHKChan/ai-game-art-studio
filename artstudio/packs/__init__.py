"""Compatibility layer over the asset-source registry (``artstudio.assets.sources``).

Packs are now *sources*: a descriptor (``artstudio/assets/descriptors/*.json`` or a user ``source.json``) + a generic
adapter (``artstudio/assets/adapters``). This module keeps the old pack API used by the CLI ``packs`` command, the
pack browser and scripts. Install packs with ``python scripts/setup_asset_packs.py <zip> …``."""
from __future__ import annotations

from pathlib import Path

from ..assets import sources as _src
from ..config import Config
from ..util import StudioError

packs_dir = _src.packs_dir


def _item_sources(cfg: Config | None = None) -> dict:
    return {s.id: s for s in _src.discover(cfg).values() if s.adapter != "layered_character"}


def get_pack(pack_id: str, cfg: Config | None = None):
    s = _item_sources(cfg).get(pack_id)
    if s is None:
        raise StudioError(f"Unknown asset pack {pack_id}. Known: {sorted(_item_sources(cfg))}")
    return s


def pack_root(pack_id: str, cfg: Config | None = None) -> Path:
    return get_pack(pack_id, cfg).root


def default_options(pack_id: str, cfg: Config | None = None) -> dict:
    return _src.default_options(get_pack(pack_id, cfg))


def _opts(pack_id: str, options: dict | None, cfg: Config | None = None) -> dict:
    return _src.options(get_pack(pack_id, cfg), options)


def list_packs(cfg: Config | None = None, mounted_only: bool = False) -> list[dict]:
    return [s.describe() for s in _item_sources(cfg).values() if s.mounted or not mounted_only]


def items(pack_id: str, options: dict | None = None, tags=None, query: str | None = None, cfg: Config | None = None) -> list[dict]:
    return _src.items(get_pack(pack_id, cfg), options, tags=tags, query=query)


def find_item(pack_id: str, item_id: str, options: dict | None = None, cfg: Config | None = None) -> dict:
    return _src.find_item(get_pack(pack_id, cfg), item_id, options)


def load(item: dict, options: dict | None = None, cfg: Config | None = None) -> dict:
    return _src.load(get_pack(item["pack"], cfg), item, options)


def tag_counts(lst: list[dict]) -> list[tuple[str, int]]:
    from collections import Counter
    c = Counter(t for i in lst for t in i["tags"])
    return c.most_common()
