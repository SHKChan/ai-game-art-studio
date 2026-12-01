"""Mounted asset sources: third-party art that lives only under ``assets_local`` (git-ignored, never copied into a
project). A source = a folder + its descriptor ``source.json`` **inside that folder**: id, title, licence,
redistributable, adapter and the adapter's ``config`` (names, tags, cell layout — no art, no pack-specific code).

Candidate folders: every sub-folder of ``<assets_local>/packs`` (or ARTSTUDIO_PACKS_DIR), ``<assets_local>/sources``
and ``<assets_local>`` itself (except ``packs``, ``sources`` and names starting with ``_`` or ``.``), plus
ARTSTUDIO_CHARKIT_DIR when set.

  * folder with ``source.json``          → a source (mounted when its adapter recognises the layout)
  * folder with ``.artstudio-ignore``    → ignored
  * any other folder                     → **unrecognised**: the user picks one of three actions —
      apply a matching template (``artstudio/assets/templates``; matched by file fingerprints), fill the descriptor in
      by hand, or ignore the folder. Nothing is written without that choice; installers
      (``scripts/setup_asset_packs.py``, ``scripts/setup_character_base.py``) apply the template as part of installing.

Only mounted sources are listed to the UI / agents.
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
    origin: str = "folder"
    descriptor: str = ""
    provides: list = field(default_factory=list)   # capabilities for generators, e.g. "craftpix-4dir-base"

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
             "path": str(self.root), "options": self.options, "kinds": self.kinds, "provides": self.provides}
        if not m:
            d["install"] = self.install
        elif with_count:
            d["count"] = len(items(self, {}))
        return d


IGNORE = ".artstudio-ignore"
DESCRIPTOR = "source.json"
TEMPLATES = Path(__file__).resolve().parent / "templates"
SKIP = {"packs", "sources"}


def packs_dir(cfg: Config | None = None) -> Path:
    env = os.environ.get("ARTSTUDIO_PACKS_DIR", "").strip()
    return clean_dir_path(env) if env else assets_local_dir(cfg) / "packs"


def _changed() -> None:
    _items_cached.cache_clear()
    from ..charkit import base
    base._BASE_CACHE.clear()


def _parse(data: dict, root: Path, origin: str, path: str) -> Source:
    miss = [k for k in REQUIRED if not data.get(k)]
    if miss:
        raise StudioError(f"Source descriptor {path} misses {miss}", code="bad_request")
    if not isinstance(data["id"], str) or not ID_RE.match(data["id"]):
        raise StudioError(f"Source id must match {ID_RE.pattern}: {data['id']!r}", code="bad_request")
    if data["adapter"] not in ADAPTERS:
        raise StudioError(f"Source {data['id']}: unknown adapter {data['adapter']}; use {sorted(ADAPTERS)}", code="bad_request")
    return Source(id=data["id"], title=data["title"], adapter=data["adapter"], root=root,
                  description=data.get("description", ""), license=data.get("license", ""),
                  redistributable=bool(data.get("redistributable", False)), install=data.get("install", ""),
                  options=data.get("options") or {}, config=data.get("config") or {}, kinds=data.get("kinds") or [],
                  origin=origin, descriptor=path, provides=list(data.get("provides") or []))


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def templates() -> dict[str, dict]:
    return {d["id"]: d for d in (_read(f) for f in sorted(TEMPLATES.glob("*.json")))}


def match_template(folder: Path) -> str | None:
    """Id of the template whose fingerprint files exist in `folder` (``all`` must all exist, one of ``any``)."""
    for tid, t in templates().items():
        m = t.get("match") or {}
        if m.get("all") and not all((folder / x).exists() for x in m["all"]):
            continue
        if m.get("any") and not any((folder / x).exists() for x in m["any"]):
            continue
        if m.get("all") or m.get("any"):
            return tid
    return None


def candidate_folders(cfg: Config | None = None) -> list[Path]:
    al = assets_local_dir(cfg)
    out = []
    for parent in (packs_dir(cfg), al / "sources", al):
        if parent.is_dir():
            out += [d for d in sorted(parent.iterdir()) if d.is_dir() and not d.name.startswith(("_", "."))
                    and not (parent == al and d.name in SKIP)]
    env = os.environ.get("ARTSTUDIO_CHARKIT_DIR", "").strip()
    if env and clean_dir_path(env).is_dir():
        out.append(clean_dir_path(env))
    seen, uniq = set(), []
    for d in out:
        k = str(d.resolve())
        if k not in seen:
            seen.add(k)
            uniq.append(d)
    return uniq


def scan(cfg: Config | None = None) -> tuple[dict[str, Source], list[dict]]:
    """→ (sources by id, unrecognised folders [{folder, path, template}])."""
    al = assets_local_dir(cfg)
    found: dict[str, Source] = {}
    unknown = []
    for d in candidate_folders(cfg):
        f = d / DESCRIPTOR
        if f.is_file():
            try:
                s = _parse(_read(f), d, "folder", str(f))
            except (StudioError, ValueError, OSError) as e:
                log.warning("bad source descriptor %s: %s", f, e)
                unknown.append({"folder": _folder_key(d, al, cfg), "path": str(d), "template": match_template(d),
                                "error": str(e)})
                continue
            found.setdefault(s.id, s)
        elif not (d / IGNORE).exists():
            unknown.append({"folder": _folder_key(d, al, cfg), "path": str(d), "template": match_template(d)})
    return found, unknown


def _folder_key(d: Path, al: Path, cfg) -> str:
    for base, prefix in ((packs_dir(cfg), "packs/"), (al / "sources", "sources/"), (al, "")):
        try:
            return prefix + d.resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            continue
    return str(d)


def discover(cfg: Config | None = None) -> dict[str, Source]:
    return scan(cfg)[0]


def unrecognised(cfg: Config | None = None) -> list[dict]:
    return scan(cfg)[1]


def not_installed(cfg: Config | None = None) -> list[dict]:
    """Templates with no matching source yet (shown with their install hint in the system view)."""
    have = set(discover(cfg))
    return [{"id": t["id"], "title": t["title"], "install": t.get("install", ""),
             "suggested_dir": (t.get("match") or {}).get("suggested_dir")}
            for t in templates().values() if t["id"] not in have]


def find_folder(folder: str, cfg: Config | None = None) -> Path:
    """A candidate folder by its key (e.g. ``packs/tiny-rpg``); refuses anything that is not a scanned folder."""
    al = assets_local_dir(cfg)
    for d in candidate_folders(cfg):
        if _folder_key(d, al, cfg) == folder or str(d) == folder:
            return d
    raise StudioError(f"Not an asset folder under assets_local: {folder}", code="bad_request")


def write_descriptor(folder: str, data: dict, cfg: Config | None = None, overwrite: bool = False) -> dict:
    """Validate a descriptor against the folder (adapter must recognise it and list items) and save it there."""
    d = find_folder(folder, cfg)
    f = d / DESCRIPTOR
    if f.exists() and not overwrite:
        raise StudioError(f"{folder} already has a source.json", code="conflict")
    data = {k: v for k, v in data.items() if k != "match"}
    s = _parse(data, d, "folder", str(f))
    other = discover(cfg).get(s.id)
    if other and other.root.resolve() != d.resolve():
        raise StudioError(f"Source id {s.id} is already used by {other.root}", code="conflict")
    if not s.mounted:
        raise StudioError(f"Adapter {s.adapter} does not recognise the layout of {folder}", code="layout_mismatch")
    n = len(s.module.items(d, default_options(s), s.config))
    if n == 0 and s.adapter != "layered_character":
        raise StudioError(f"Adapter {s.adapter} found no items in {folder}", code="layout_mismatch")
    from ..util import write_json
    write_json(f, data)
    (d / IGNORE).unlink(missing_ok=True)
    _changed()
    return {"folder": folder, "path": str(f), "source": s.describe(), "items": n}


def apply_template(folder: str, template_id: str | None = None, cfg: Config | None = None, overwrite: bool = False) -> dict:
    d = find_folder(folder, cfg)
    tid = template_id or match_template(d)
    t = templates().get(tid or "")
    if not t:
        raise StudioError(f"No template matches {folder}; fill the descriptor in by hand", code="no_template")
    return write_descriptor(folder, t, cfg, overwrite)


def install_descriptor(folder: Path, template_id: str) -> Path:
    """Installers: write a template as ``source.json`` into the folder they just filled (keeps an existing one)."""
    folder = Path(folder)
    f = folder / DESCRIPTOR
    if not f.exists():
        t = {k: v for k, v in templates()[template_id].items() if k != "match"}
        from ..util import write_json
        write_json(f, t)
        _changed()
    return f


def ignore_folder(folder: str, cfg: Config | None = None, undo: bool = False) -> dict:
    d = find_folder(folder, cfg)
    if undo:
        (d / IGNORE).unlink(missing_ok=True)
    else:
        (d / IGNORE).write_text("ignored by AI Game Art Studio (delete this file to show the folder again)\n",
                                encoding="utf-8")
    _changed()
    return {"folder": folder, "ignored": not undo}


def adapters_help() -> dict:
    return {k: (m.__doc__ or "").strip() for k, m in ADAPTERS.items()}


def sources(cfg: Config | None = None, mounted_only: bool = True) -> list[Source]:
    return [s for s in discover(cfg).values() if s.mounted or not mounted_only]


def get(source_id: str, cfg: Config | None = None, require_mounted: bool = False) -> Source:
    s = discover(cfg).get(source_id)
    if s is None:
        t = templates().get(source_id)
        hint = f" Install: {t['install']}" if t and t.get("install") else ""
        raise StudioError(f"Asset source {source_id} is not installed (no folder with its source.json).{hint}",
                          code="pack_missing")
    if require_mounted and not s.mounted:
        raise StudioError(f"Asset source {source_id} is not mounted under assets_local.",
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
