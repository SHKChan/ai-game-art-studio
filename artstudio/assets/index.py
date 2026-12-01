"""AssetIndex — one query over a project's owned assets and its links to mounted sources (and, optionally, the
not-yet-imported items of mounted sources). Shared by the UI, the CLI and agents; it reads manifests, not folders,
so the workspace layout can change underneath it.

ownership: ``owned``  generated / procedural / edited / imported own files, stored in the project;
           ``linked`` a reference to a source item (source_id, item_id, fingerprint); frames are a cache outside the
                      project and the asset is hidden while its source is not mounted.
"""
from __future__ import annotations

from ..tagging import normalize_tags
from ..util import StudioError
from . import sources as src


def summary(a: dict) -> dict:
    link = a.get("link") or {}
    anim = a.get("animation") or {}
    frames = anim.get("frames") or []
    return {"id": a["id"], "project_id": a["project_id"], "name": a["name"], "type": a["type"],
            "tags": a.get("tags", []), "ownership": a.get("ownership", "owned"),
            "source_id": link.get("source_id"), "item_id": link.get("item_id"), "character_id": a.get("character_id"),
            "status": a.get("status"), "derived_from": a.get("derived_from"), "frames": len(frames),
            "is_test_fixture": bool((a.get("provider") or {}).get("is_test_fixture")),
            "thumb": f"/files/{a['project_id']}/assets/{a['id']}/{frames[0]['file']}" if frames and a.get("ownership") != "linked" else None,
            "updated_at": a.get("updated_at")}


def search(studio, project: str | None = None, tags=None, type: str | None = None, source: str | None = None,
           character: str | None = None, status: str | None = None, ownership: str | None = None,
           query: str | None = None, include_source_items: bool = False, limit: int = 200) -> dict:
    """Filter assets (all projects when `project` is None). Every tag must match; `query` is a substring of
    name / id / tags. With include_source_items, items of mounted sources that are not imported yet are listed too."""
    if ownership not in (None, "owned", "linked"):
        raise StudioError("ownership must be owned or linked", code="bad_request")
    want = normalize_tags(tags or [])
    projects = [project] if project else [p["id"] for p in studio.ws.list_projects()]
    out = []
    for pid in projects:
        for a in studio.ws.list_assets(pid, character_id=character):
            s = summary(a)
            if type and s["type"] != type or status and s["status"] != status or ownership and s["ownership"] != ownership:
                continue
            if source and s["source_id"] != source and (s.get("derived_from") or {}).get("source_id") != source:
                continue
            if want and not all(t in s["tags"] for t in want):
                continue
            if query and query.lower() not in (s["name"] + " " + s["id"] + " " + " ".join(s["tags"])).lower():
                continue
            out.append(s)
    res = {"count": len(out), "assets": sorted(out, key=lambda x: x["updated_at"] or 0, reverse=True)[:limit]}
    if include_source_items:
        linked = {(x["source_id"], x["item_id"]) for x in out if x["ownership"] == "linked"}
        extra = []
        for s in src.sources(studio.cfg):
            if source and s.id != source:
                continue
            for it in src.items(s, {}, tags=want, query=query):
                if (s.id, it["id"]) not in linked and (not type or it["type"] == type):
                    extra.append({"source_id": s.id, "item_id": it["id"], "name": it["name"], "type": it["type"],
                                  "tags": it["tags"], "imported": False})
        res["source_items"] = extra[:limit]
        res["source_items_count"] = len(extra)
    return res
