"""Asset library housekeeping: favourites, collections, batch edits, trash, duplicates and disk use.

``projects/<pid>/library.json`` holds what is about assets but not in them (so it also works for linked, read-only ones):
favourites, collections, saved searches. Deleted assets go to ``<workspace>/tmp/trash`` and can be put back; only
``purge`` really deletes and is a human decision.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from .util import StudioError, check_id, new_id, now, read_json, slug, write_json

EMPTY = {"favorites": [], "collections": [], "searches": []}
BATCH = ("tag_add", "tag_remove", "favorite", "unfavorite", "collect", "uncollect", "character", "type", "decision", "rename", "delete", "duplicate", "copy_to", "move_to")
TRASH_RE = re.compile(r"^(?P<pid>[a-z0-9][a-z0-9_-]*?)--(?P<aid>[a-z0-9][a-z0-9_-]*)-(?P<u>[0-9a-f]{6})(?P<link>\.link\.json)?$")


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


class Library:
    def __init__(self, studio):
        self.s, self.ws = studio, studio.ws

    # ---------- favourites, collections, searches
    def _file(self, pid):
        return self.ws.project_dir(pid) / "library.json"

    def get(self, pid: str) -> dict:
        self.ws.get_project(pid)
        f = self._file(pid)
        d = read_json(f) if f.is_file() else {}
        return {k: d.get(k) or [] for k in EMPTY}

    def _save(self, pid, d):
        write_json(self._file(pid), d)
        return d

    def _collection(self, d, cid):
        c = next((c for c in d["collections"] if c["id"] == cid), None)
        if not c:
            raise StudioError("Unknown collection", code="bad_request")
        return c

    def save_collection(self, pid: str, name: str, cid: str | None = None, assets: list[str] | None = None) -> dict:
        name = str(name or "").strip()[:60]
        if not name:
            raise StudioError("Give the collection a name", code="bad_setting")
        d = self.get(pid)
        if any(c["name"] == name and c["id"] != cid for c in d["collections"]):
            raise StudioError(f"There already is a collection “{name}”", code="exists")
        if cid:
            c = self._collection(d, cid)
            c["name"] = name
        else:
            c = {"id": (slug(name)[:20].strip("-") or "set") + "-" + new_id()[:4], "name": name, "assets": [], "created_at": now()}
            d["collections"].append(c)
        if assets:
            c["assets"] = list(dict.fromkeys(c["assets"] + assets))
        self._save(pid, d)
        return c

    def delete_collection(self, pid: str, cid: str) -> dict:
        """Removes the collection only; its assets stay."""
        d = self.get(pid)
        self._collection(d, cid)
        d["collections"] = [c for c in d["collections"] if c["id"] != cid]
        self._save(pid, d)
        return {"deleted": cid}

    def save_search(self, pid: str, name: str, filters: dict | None) -> dict:
        d = self.get(pid)
        d["searches"] = [x for x in d["searches"] if x["name"] != name]
        if filters:
            d["searches"].append({"name": str(name).strip()[:40] or "search", "filters": filters})
        return self._save(pid, d)

    # ---------- batch
    def batch(self, pid: str, action: str, ids: list[str], value=None) -> dict:
        """One action on many assets. Returns {"done": [...], "failed": {id: why}, ...}; one bad asset does not stop the rest."""
        if action not in BATCH:
            raise StudioError(f"action must be one of {list(BATCH)}", code="bad_request")
        ids = [check_id(i, "asset id") for i in dict.fromkeys(ids or [])]
        if not ids:
            raise StudioError("Select at least one asset", code="nothing_selected")
        if action in ("favorite", "unfavorite", "collect", "uncollect"):
            d = self.get(pid)
            tgt = d["favorites"] if "favorite" in action else self._collection(d, value)["assets"]
            tgt[:] = [x for x in tgt if x not in ids] if action.startswith("un") else list(dict.fromkeys(tgt + ids))
            self._save(pid, d)
            return {"done": ids, "failed": {}}
        if action in ("copy_to", "move_to"):
            self.ws.get_project(value)
            if value == pid:
                raise StudioError("Choose another project", code="bad_request")
        if action == "character" and value:
            self.ws.get_character(pid, value)
        done, failed, new = [], {}, []
        for i, aid in enumerate(ids):
            try:
                r = self._one(pid, action, aid, value, i)
                done.append(aid)
                if r:
                    new.append(r)
            except (StudioError, OSError) as e:
                failed[aid] = str(e)
        if action in ("delete", "move_to") and done:
            d = self.get(pid)
            gone = set(done)
            d["favorites"] = [x for x in d["favorites"] if x not in gone]
            for c in d["collections"]:
                c["assets"] = [x for x in c["assets"] if x not in gone]
            self._save(pid, d)
        return {"done": done, "failed": failed, **({"created": new} if new else {})}

    def _one(self, pid, action, aid, value, i):
        ws = self.ws
        if action == "delete":
            if not ((ws.project_dir(pid) / "assets" / aid).is_dir() or ws.link_path(pid, aid).is_file()):
                raise StudioError(f"Unknown asset {aid}")
            ws.delete_asset(pid, aid)
            return None
        if action == "decision":
            ws.set_decision(pid, aid, value)
            return None
        if action in ("duplicate", "copy_to", "move_to"):
            new = self.copy(pid, aid, value if action != "duplicate" else pid)
            if action == "move_to":
                ws.delete_asset(pid, aid)
            return new
        a = ws.get_asset(pid, aid)
        if action == "tag_add":
            a["tags"] = list(a.get("tags", [])) + list(value or [])
        elif action == "tag_remove":
            from .tagging import normalize_tags
            rm = set(normalize_tags(value or [])) | set(value or [])
            a["tags"] = [t for t in a.get("tags", []) if t not in rm]
        elif action == "character":
            a["character_id"] = value or None
        elif action == "type":
            ws.require_owned(a)
            a["type"] = value
        elif action == "rename":
            v = str(value or "").strip()
            if not v:
                raise StudioError("Enter a name", code="bad_setting")
            a["name"] = v.replace("{name}", a["name"]).replace("{n}", str(i + 1)).replace("{nn}", f"{i + 1:02d}")[:120]
        ws.save_asset(a)
        return None

    def copy(self, pid: str, aid: str, to: str) -> str:
        """Full copy (frames, sources, recipe) without the version history. Linked assets stay links."""
        a = self.ws.get_asset(pid, aid)
        new = slug(a["name"]) + "-" + new_id()[:6]
        name = a["name"] if to != pid else (a["name"] + " (copy)")[:120]
        if a.get("ownership") == "linked":
            rec = dict(read_json(self.ws.link_path(pid, aid)), id=new, project_id=to, name=name, created_at=now(),
                       **({"character_id": None} if to != pid else {}))
            self.ws.save_link(rec)
            return new
        dst = self.ws.project_dir(to) / "assets" / new
        shutil.copytree(self.ws.asset_dir(pid, aid), dst, ignore=shutil.ignore_patterns("versions"))
        (dst / "versions").mkdir(exist_ok=True)
        b = dict(a, id=new, project_id=to, name=name, versions=[], exports=[], created_at=now())
        if to != pid:
            b["character_id"] = None
            if b.get("animation"):
                b["animation"] = dict(b["animation"], layers=[])     # layers point to assets of the old project
            doc = (a.get("procedural") or {}).get("doc_id")
            src = self.ws.engine_home(pid) / "documents" / doc if doc else None
            if src and src.is_dir():
                shutil.copytree(src, self.ws.engine_home(to) / "documents" / doc, dirs_exist_ok=True)
        write_json(dst / "asset.json", b)
        self.ws.save_asset(b)
        return new

    # ---------- trash
    @property
    def trash(self) -> Path:
        return self.ws.root / "tmp" / "trash"

    def trash_list(self, pid: str | None = None) -> dict:
        out = []
        for p in (self.trash.iterdir() if self.trash.is_dir() else []):
            m = TRASH_RE.match(p.name)
            if not m:
                continue
            link = bool(m["link"])
            try:
                a = read_json(p if link else p / "asset.json")
            except (OSError, ValueError):
                continue
            proj = a.get("project_id") or m["pid"]
            if pid and proj != pid:
                continue
            fr = (a.get("animation") or {}).get("frames") or []
            out.append({"key": p.name, "asset_id": a["id"], "project_id": proj, "name": a.get("name"), "type": a.get("type"), "linked": link,
                        "deleted_at": p.stat().st_mtime if link else self._deleted_at(p), "thumb": bool(fr and (p / fr[0]["file"]).is_file())})
        return {"items": sorted(out, key=lambda x: x["deleted_at"], reverse=True)}

    @staticmethod
    def _deleted_at(p: Path) -> float:
        return p.stat().st_ctime

    def _trash_path(self, key: str) -> Path:
        if not isinstance(key, str) or not TRASH_RE.match(key):
            raise StudioError("Unknown trash entry", code="bad_request")
        p = self.trash / key
        if not p.exists():
            raise StudioError("This entry is no longer in the trash", code="bad_request")
        return p

    def trash_thumb(self, key: str) -> Path:
        p = self._trash_path(key)
        a = read_json(p / "asset.json")
        from .util import safe_join
        return safe_join(p, a["animation"]["frames"][0]["file"])

    def trash_restore(self, keys: list[str]) -> dict:
        done, failed = [], {}
        for k in keys:
            try:
                p = self._trash_path(k)
                link = k.endswith(".link.json")
                a = read_json(p if link else p / "asset.json")
                pid, aid = a["project_id"], a["id"]
                self.ws.get_project(pid)
                dst = self.ws.link_path(pid, aid) if link else self.ws.project_dir(pid) / "assets" / aid
                if dst.exists() or self.ws.link_path(pid, aid).exists() or (self.ws.project_dir(pid) / "assets" / aid).exists():
                    raise StudioError("An asset with this id exists again", code="exists")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(dst))
                done.append(aid)
            except (StudioError, OSError, KeyError, ValueError) as e:
                failed[k] = str(e)
        return {"restored": done, "failed": failed}

    def trash_purge(self, keys: list[str] | None = None) -> dict:
        """Delete for good. keys=None empties the trash (assets only; project trash is left alone)."""
        keys = [x["key"] for x in self.trash_list()["items"]] if keys is None else keys
        n = freed = 0
        for k in keys:
            p = self._trash_path(k)
            freed += _size(p)
            p.unlink() if p.is_file() else shutil.rmtree(p)
            n += 1
        return {"deleted": n, "freed": freed}

    # ---------- duplicates + storage
    def duplicates(self, pid: str) -> dict:
        """Assets whose frames are pixel-identical files. Reads every frame of the project once."""
        groups: dict = {}
        for a in self.ws.list_assets(pid):
            fr = (a.get("animation") or {}).get("frames") or []
            if not fr:
                continue
            h = hashlib.sha1()
            try:
                from PIL import Image
                for f in fr:
                    with Image.open(self.ws.asset_dir(pid, a["id"]) / f["file"]) as im:
                        im = im.convert("RGBA")
                        h.update(repr(im.size).encode() + im.tobytes())
            except OSError:
                continue
            groups.setdefault(h.hexdigest(), []).append({"id": a["id"], "name": a["name"], "linked": a.get("ownership") == "linked", "updated_at": a["updated_at"]})
        return {"groups": [sorted(g, key=lambda x: x["updated_at"]) for g in groups.values() if len(g) > 1]}

    def storage(self) -> dict:
        r = self.ws.root
        vers = sum(_size(v) for v in (r / "projects").glob("*/assets/*/versions"))
        parts = {"projects": _size(r / "projects") - vers, "versions": vers, "exports": sum(_size(x) for x in (r / "projects").glob("*/exports")),
                 "cache": _size(r / "cache"), "trash": _size(self.trash), "project_trash": _size(r / "_trash"),
                 "temp": _size(r / "tmp") - _size(self.trash), "jobs": _size(r / "jobs") + _size(r / "flow")}
        parts["projects"] -= parts["exports"]
        u = shutil.disk_usage(r)
        return {"parts": parts, "total": sum(parts.values()), "disk_free": u.free, "root": str(r)}

    def cleanup(self, what: list[str]) -> dict:
        """cache: rebuilt when needed. temp: leftovers of finished jobs. jobs: finished job records older than 14 days."""
        freed = 0
        for w in what:
            if w == "cache":
                freed += _size(self.ws.root / "cache")
                shutil.rmtree(self.ws.root / "cache", ignore_errors=True)
            elif w == "temp":
                if self.s.jobs.queue_state()["running"]:
                    raise StudioError("Wait until the running jobs are finished", code="busy")
                for p in (self.ws.root / "tmp").iterdir():
                    if p != self.trash:
                        freed += _size(p)
                        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
            elif w == "jobs":
                before = _size(self.ws.root / "jobs") + _size(self.ws.root / "flow")
                self.s.jobs.clear(14)
                freed += max(0, before - _size(self.ws.root / "jobs") - _size(self.ws.root / "flow"))
            else:
                raise StudioError("what must be cache, temp or jobs", code="bad_request")
        return {"freed": freed, "storage": self.storage()}
