"""Mounted asset sources: third-party art that lives only under ``assets_local`` (git-ignored, never copied into a
project). A source = a folder + a descriptor (``source.json``): id, title, licence, redistributable, adapter and the
adapter's ``config`` (names, tags, cell layout — no art, no pack-specific code).

Descriptors come from two places:
  * built-in descriptors for the packs the studio knows (``artstudio/assets/descriptors/*.json``); their folder is
    ``root.base`` (``packs`` → ``<assets_local>/packs`` or ARTSTUDIO_PACKS_DIR, ``charkit`` → ``craftpix-base`` or
    ARTSTUDIO_CHARKIT_DIR, ``assets_local``) + ``root.dir``;
  * user descriptors: any ``source.json`` in ``<assets_local>/sources/<dir>/`` or ``<assets_local>/packs/<dir>/``
    (the descriptor's folder is the source root). A user descriptor with a built-in id overrides it.

A source is **mounted** when its folder exists and its adapter recognises the layout. Only mounted sources are listed
to the UI / agents; known but unmounted ones appear only in the system view with their install hint.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..config import Config, assets_local_dir, clean_dir_path
from ..tagging import normalize_tags
from ..util import ID_RE, StudioError
from .adapters import ADAPTERS

log = logging.getLogger("artstudio.assets")
BUILTIN = Path(__file__).resolve().parent / "descriptors"
REQUIRED = ("id", "title", "adapter")


@dataclass
class Source:
    id: str
    title: str
    adapter: str
    root: Path
    description: str = ""
    license: str = ""
    redistributable: bool = False
    install: str = ""
    options: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    kinds: list = field(default_factory=list)
    origin: str = "builtin"          # builtin | user
    descriptor: str = ""

    @property
    def module(self):
        return ADAPTERS[self.adapter]

    @property
    def mounted(self) -> bool:
        try:
            return self.root.is_dir() and bool(self.module.available(self.root, self.config))
        except OSError:
            return False

    def describe(self, with_count: bool = True) -> dict:
        m = self.mounted
        d = {"id": self.id, "title": self.title, "description": self.description, "adapter": self.adapter,
             "license": self.license, "redistributable": self.redistributable, "mounted": m, "available": m,
             "path": str(self.root), "options": self.options, "kinds": self.kinds, "origin": self.origin}
        if not m:
            d["install"] = self.install
        elif with_count:
            d["count"] = len(items(self, {}))
        return d


def packs_dir(cfg: Config | None = None) -> Path:
    env = os.environ.get("ARTSTUDIO_PACKS_DIR", "").strip()
    return clean_dir_path(env) if env else assets_local_dir(cfg) / "packs"


def _base_dir(base: str, cfg: Config | None) -> Path:
    if base == "packs":
        return packs_dir(cfg)
    if base == "charkit":
        from ..charkit.base import base_dir
        return base_dir(cfg)
    return assets_local_dir(cfg)


def _parse(data: dict, root: Path, origin: str, path: str) -> Source:
    miss = [k for k in REQUIRED if not data.get(k)]
    if miss:
        raise StudioError(f"Source descriptor {path} misses {miss}", code="bad_request")
    if not ID_RE.match(data["id"]):
        raise StudioError(f"Source id must match {ID_RE.pattern}: {data['id']!r}", code="bad_request")
    if data["adapter"] not in ADAPTERS:
        raise StudioError(f"Source {data['id']}: unknown adapter {data['adapter']}; use {sorted(ADAPTERS)}", code="bad_request")
    return Source(id=data["id"], title=data["title"], adapter=data["adapter"], root=root,
                  description=data.get("description", ""), license=data.get("license", ""),
                  redistributable=bool(data.get("redistributable", False)), install=data.get("install", ""),
                  options=data.get("options") or {}, config=data.get("config") or {}, kinds=data.get("kinds") or [],
                  origin=origin, descriptor=path)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def discover(cfg: Config | None = None) -> dict[str, Source]:
    out: dict[str, Source] = {}
    for f in sorted(BUILTIN.glob("*.json")):
        data = _read(f)
        r = data.get("root") or {}
        out[data["id"]] = _parse(data, _base_dir(r.get("base", "assets_local"), cfg) / r.get("dir", ""), "builtin", f.name)
    for parent in (assets_local_dir(cfg) / "sources", packs_dir(cfg)):
        if not parent.is_dir():
            continue
        for f in sorted(parent.glob("*/source.json")):
            try:
                s = _parse(_read(f), f.parent, "user", str(f))
            except (StudioError, ValueError, OSError) as e:
                log.warning("bad source descriptor %s: %s", f, e)
                continue
            out[s.id] = s
    return out


def sources(cfg: Config | None = None, mounted_only: bool = True) -> list[Source]:
    return [s for s in discover(cfg).values() if s.mounted or not mounted_only]


def get(source_id: str, cfg: Config | None = None, require_mounted: bool = False) -> Source:
    s = discover(cfg).get(source_id)
    if s is None:
        raise StudioError(f"Unknown asset source {source_id}", code="source_unknown")
    if require_mounted and not s.mounted:
        raise StudioError(f"Asset source {source_id} is not mounted under assets_local. {s.install}".strip(),
                          code="pack_missing")
    return s


def default_options(s: Source) -> dict:
    return {k: v.get("default") for k, v in s.options.items()}


def options(s: Source, given: dict | None) -> dict:
    o = default_options(s)
    for k, v in (given or {}).items():
        spec = s.options.get(k)
        if spec is None:
            raise StudioError(f"Unknown option {k} for source {s.id}")
        if "enum" in spec and v not in spec["enum"]:
            raise StudioError(f"Option {k} must be one of {spec['enum']}")
        o[k] = bool(v) if spec.get("type") == "boolean" else v
    return o


@lru_cache(maxsize=32)
def _items_cached(source_id: str, adapter: str, root: str, cfg_key: str, opts_key: tuple, mtime: float) -> tuple:
    config = json.loads(cfg_key)
    out = []
    for it in ADAPTERS[adapter].items(Path(root), dict(opts_key), config):
        it = dict(it, source=source_id, pack=source_id)
        it["tags"] = normalize_tags(list(it.get("tags", [])) + ["pack", source_id])
        out.append(it)
    return tuple(out)


def items(s: Source, given: dict | None = None, tags=None, query: str | None = None) -> list[dict]:
    """Items of a mounted source (empty when unmounted); every tag in `tags` must match, `query` is a substring."""
    if not s.mounted:
        return []
    o = options(s, given)
    lst = list(_items_cached(s.id, s.adapter, str(s.root), json.dumps(s.config),
                             tuple(sorted(o.items())), s.root.stat().st_mtime))
    want = normalize_tags(tags or [])
    if want:
        lst = [i for i in lst if all(t in i["tags"] for t in want)]
    if query:
        q = query.lower()
        lst = [i for i in lst if q in (i["name"] + " " + i["id"] + " " + " ".join(i["tags"])).lower()]
    return lst


def find_item(s: Source, item_id: str, given: dict | None = None) -> dict:
    for it in items(s, given):
        if it["id"] == item_id:
            return it
    raise StudioError(f"Unknown item {item_id} in source {s.id} (is it mounted?)")


def load(s: Source, item: dict, given: dict | None = None) -> dict:
    if not s.mounted:
        raise StudioError(f"Asset source {s.id} is not mounted. {s.install}".strip(), code="pack_missing")
    return s.module.load(item, s.root, options(s, given), s.config)


def fingerprint(s: Source, item: dict) -> str:
    """Content hash of an item's source file(s) — recorded on linked assets to notice changed packs."""
    import hashlib
    h = hashlib.sha256()
    for key in ("file", "manifest"):
        if item.get(key):
            p = s.root / item[key]
            if p.is_file():
                h.update(p.read_bytes())
    return h.hexdigest()[:16]
