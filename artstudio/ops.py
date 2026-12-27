"""Declarative operation table: one definition per studio capability, exposed to the CLI (``artstudio char3d ...``),
the HTTP API (``GET /api/ops``, ``POST /api/ops/<name>``; agents: ``/api/agent/ops/<name>``) and MCP tools
(``python -m artstudio.mcp``), so the three never drift.

Each Op lists typed params; ``human_only`` ops (approvals) are refused unless the caller is a human: the web UI,
or the CLI with ``--i-am-human``. MCP never exposes them. A result dict may carry ``images`` (PNG data URLs): MCP
returns them as image content, the CLI / HTTP keep them as JSON.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .util import StudioError


@dataclass
class Param:
    name: str
    type: str = "str"          # str | int | bool | json | list | path
    required: bool = False
    help: str = ""
    choices: tuple | None = None
    default: Any = None
    human_only: bool = False   # setting this param (truthy) is a human decision


@dataclass
class Op:
    name: str
    cli: tuple[str, str]       # (group, command): artstudio <group> <command>
    summary: str
    params: list[Param]
    handler: Callable[..., Any]
    human_only: bool = False
    mcp: bool = True
    tags: tuple = field(default_factory=tuple)
    perm: str = ""             # permission an agent needs (flow.AGENT_RIGHTS)


def _c3(s):
    return s.char3d


P_PROJECT = Param("project", required=True, help="project id")
P_CHAR = Param("character", required=True, help="character id")

OPS: list[Op] = [
    Op("system_health", ("char3d", "health"), "Blender / ComfyUI (+ models) / scipy readiness for the 3D pipeline, with fixes.",
       [Param("skip_models", "bool", help="do not query ComfyUI for model files")],
       lambda s, a: _c3(s).health(check_models=not a.get("skip_models"))),
    Op("char3d_create", ("char3d", "create"), "Create a character with a 3D pipeline from a concept image.",
       [P_PROJECT, Param("name", required=True, help="character name"),
        Param("concept", "path", required=True, help="concept image (also the palette source)"),
        Param("weapon", choices=("staff", "bow", "greatsword"), default="staff"),
        Param("attack_style", choices=("staff_strike", "quick_cast", "none"), default="quick_cast",
              help="staff only: quick_cast reuses Cast_Spell; staff_strike is not implemented yet; none = no attack"),
        Param("grade", choices=("chibi", "witch", "knight", "archer"), default="witch", help="albedo grading profile"),
        Param("palette_profile", choices=("witch", "knight", "archer"), default="witch"),
        Param("actions", "list", help="subset of idle walk attack cast hit death (idle + walk always included)"),
        Param("manual", "bool", help="do not auto-continue deterministic steps after inputs / approvals"),
        Param("character", help="use an existing character id instead of creating one")],
       lambda s, a: _c3(s).create(a["project"], a["name"], Path(a["concept"]), actions=a.get("actions"),
                                  weapon=a.get("weapon") or "staff", attack_style=a.get("attack_style") or "quick_cast",
                                  grade=a.get("grade") or "witch", palette_profile=a.get("palette_profile") or "witch",
                                  auto_continue=not a.get("manual"), character_id=a.get("character"))),
    Op("char3d_list", ("char3d", "list"), "Characters with a 3D pipeline in a project: node statuses (the studio's board).",
       [P_PROJECT], lambda s, a: {"characters": _c3(s).board(a["project"])}),
    Op("char3d_status", ("char3d", "status"), "Pipeline nodes, statuses and what it is waiting for.",
       [P_PROJECT, P_CHAR], lambda s, a: _c3(s).status(a["project"], a["character"])),
    Op("char3d_submit", ("char3d", "submit"),
       "Submit the clean A-pose four-view sheet (Front/Left/Back/Right, no black outlines) + standalone weapon image.",
       [P_PROJECT, P_CHAR, Param("sheet", "path", required=True), Param("weapon", "path", required=True),
        Param("note", default=""), Param("source", default="agent", help="agent | upload | codex"),
        Param("test_fixture", "bool", help="mark the inputs as test fixtures (never art)")],
       lambda s, a: _c3(s).submit(a["project"], a["character"], "fourview",
                                  {"sheet": Path(a["sheet"]), "weapon": Path(a["weapon"])}, a.get("note") or "",
                                  a.get("source") or "agent", bool(a.get("test_fixture")))),
    Op("char3d_run", ("char3d", "run"), "Run ready steps until the pipeline waits for an input, a review or a failure.",
       [P_PROJECT, P_CHAR, Param("wait", "bool", help="run in this process instead of queueing a job")],
       lambda s, a: (_c3(s).run(a["project"], a["character"]) if a.get("wait") else
                     s.jobs.submit("char3d_run", {"character_id": a["character"]}, project_id=a["project"],
                                   label=f"3D pipeline {a['character']}"))),
    Op("char3d_rerun", ("char3d", "rerun"), "Rerun one node with parameter overrides; everything downstream becomes stale.",
       [P_PROJECT, P_CHAR, Param("node", required=True, help="e.g. slice, model3d, build, anim_walk, sync"),
        Param("params", "json", help='overrides, e.g. {"slot_order":"front,right,back,left"} or {"pixel_amp":2.4}'),
        Param("no_run", "bool", help="only mark the node; do not queue a run")],
       lambda s, a: _c3(s).rerun(a["project"], a["character"], a["node"], a.get("params"), run=not a.get("no_run"))),
    Op("char3d_set_profile", ("char3d", "profile"), "Update the character profile (weapon, attack_style, grade, rig...).",
       [P_PROJECT, P_CHAR, Param("patch", "json", required=True)],
       lambda s, a: _c3(s).set_profile(a["project"], a["character"], a["patch"])),
    Op("review_queue", ("char3d", "queue"),
       "Review inbox: 3D gates + submitted assets waiting for a person (awaiting_review) or reworks for the agent (rejected).",
       [Param("project"), Param("status", choices=("awaiting_review", "rejected", "all"), default="awaiting_review")],
       lambda s, a: s.review_queue(a.get("project"), a.get("status") or "awaiting_review")),
    Op("review_get", ("char3d", "show"), "What a 3D gate shows (output files, auto-checks) and its review history; "
       "images=true attaches up to 4 output images.",
       [P_PROJECT, P_CHAR, Param("gate", required=True), Param("images", "bool", help="attach output images")],
       lambda s, a: _with_gate_images(_c3(s).review_get(a["project"], a["character"], a["gate"]), a.get("images"))),
    Op("char3d_review", ("char3d", "review"), "Approve or rework a gate (HUMAN ONLY).",
       [P_PROJECT, P_CHAR, Param("gate", required=True), Param("decision", required=True, choices=("approved", "rejected")),
        Param("reasons", "list", help="reason codes, e.g. clipping silhouette:left"), Param("note", default=""),
        Param("annotations", "json", help='[{"x":0.4,"y":0.2,"direction":"left","frame":3,"note":"..."}]')],
       lambda s, a: _c3(s).review(a["project"], a["character"], a["gate"], a["decision"], a.get("reasons"),
                                  a.get("note") or "", a.get("annotations")),
       human_only=True, mcp=False),
]
# ---------------------------------------------------------------- asset manager (P2)
def _src():
    from .assets import sources
    return sources


def _sources(s, a):
    from .assets import sources as src
    lst = src.sources(s.cfg, mounted_only=not a.get("all"))
    out = {"sources": [x.describe() for x in lst]}
    if a.get("all"):
        out["unrecognised"] = src.unrecognised(s.cfg)
        out["not_installed"] = src.not_installed(s.cfg)
    return out


def _search(s, a):
    from .assets import index
    return index.search(s, a.get("project"), tags=a.get("tags"), type=a.get("type"), source=a.get("source"),
                        character=a.get("character"), status=a.get("status"), ownership=a.get("ownership"),
                        query=a.get("query"), include_source_items=bool(a.get("source_items")), limit=a.get("limit") or 200)


def _asset_get(s, a):
    from .assets import index
    x = s.ws.get_asset(a["project"], a["asset"])
    return {"summary": index.summary(x), "manifest": x, "dir": str(s.ws.asset_dir(a["project"], a["asset"]))}


OPS += [
    Op("source_list", ("assets", "sources"), "Mounted asset sources under assets_local (licence, adapter, item count).",
       [Param("all", "bool", help="also list known sources that are not mounted, with install hints")], _sources),
    Op("source_templates", ("assets", "templates"), "Descriptor templates (known packs) and adapter help for writing source.json.",
       [], lambda s, a: {"templates": _src().templates(),
                         "adapters": _src().adapters_help()}),
    Op("source_apply_template", ("assets", "use-template"),
       "Unrecognised folder → write the matching template as its source.json (HUMAN ONLY).",
       [Param("folder", required=True, help="folder key from `assets sources --all`, e.g. packs/tiny-rpg"),
        Param("template", help="template id (default: the one that matches)"), Param("overwrite", "bool")],
       lambda s, a: _src().apply_template(
           a["folder"], a.get("template"), s.cfg, bool(a.get("overwrite"))), human_only=True, mcp=False),
    Op("source_create", ("assets", "describe"),
       "Unrecognised folder → save a hand-written source.json after checking the adapter reads it (HUMAN ONLY).",
       [Param("folder", required=True), Param("descriptor", "json", required=True,
                                               help='{"id","title","adapter","license","redistributable","config":{...}}'),
        Param("overwrite", "bool")],
       lambda s, a: _src().write_descriptor(
           a["folder"], a["descriptor"], s.cfg, bool(a.get("overwrite"))), human_only=True, mcp=False),
    Op("source_ignore", ("assets", "ignore"), "Unrecognised folder → ignore it (or --undo) (HUMAN ONLY).",
       [Param("folder", required=True), Param("undo", "bool")],
       lambda s, a: _src().ignore_folder(
           a["folder"], s.cfg, bool(a.get("undo"))), human_only=True, mcp=False),
    Op("asset_search", ("assets", "search"), "Search owned + linked assets by tags / type / source / character / status.",
       [Param("project"), Param("tags", "list", help="every tag must match (English)"), Param("type"), Param("source"),
        Param("character"), Param("status"), Param("ownership", choices=("owned", "linked")), Param("query"),
        Param("source_items", "bool", help="also list items of mounted sources not added to the project yet"),
        Param("limit", "int")], _search),
    Op("asset_get", ("assets", "show"), "One asset: summary, full manifest and its folder.",
       [P_PROJECT, Param("asset", required=True)], _asset_get),
    Op("asset_link", ("assets", "link"), "Add mounted source items to a project as linked assets (no frames copied).",
       [P_PROJECT, Param("source", required=True), Param("items", "list"), Param("tags", "list"), Param("query"),
        Param("options", "json"), Param("copy", "bool", help="owned copy instead (redistributable sources only)")],
       lambda s, a: s.import_pack(a["project"], a["source"], a.get("items"), tags=a.get("tags"), query=a.get("query"),
                                  options=a.get("options"), link=not a.get("copy"))),
    Op("asset_fork", ("assets", "fork"), "Editable owned copy of a linked asset (records derived_from).",
       [P_PROJECT, Param("asset", required=True), Param("name")],
       lambda s, a: s.fork_asset(a["project"], a["asset"], a.get("name"))),
    Op("assets_migrate_links", ("assets", "migrate"),
       "Turn pack items copied into a project (before 0.10) into links; copied frames go to the workspace trash. "
       "Without --confirm only reports. HUMAN ONLY with --confirm.",
       [P_PROJECT, Param("confirm", "bool", human_only=True)],
       lambda s, a: s.migrate_pack_links(a["project"], bool(a.get("confirm")))),
]

# ---------------------------------------------------------------- images in results (MCP shows them)
IMAGE_EXT = (".png", ".gif", ".webp", ".jpg", ".jpeg")


def _png_url(im, max_side: int = 1536) -> str:
    import base64
    import io
    from PIL import Image
    im = im.convert("RGBA")
    if max(im.size) > max_side:     # shrink by an integer factor (nearest) so pixel art stays crisp
        f = -(-max(im.size) // max_side)
        im = im.resize((max(1, im.width // f), max(1, im.height // f)), Image.NEAREST)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _strip(frames, max_w: int = 1536, max_frames: int = 16):
    """Frames side by side, integer nearest upscale so small sprites are readable."""
    from PIL import Image
    if len(frames) > max_frames:
        step = -(-len(frames) // max_frames)
        frames = frames[::step]
    w, h = max(f.width for f in frames), max(f.height for f in frames)
    scale = max(1, min(4, 192 // max(1, h), max_w // max(1, w * len(frames) + 2 * (len(frames) - 1))))
    out = Image.new("RGBA", ((w * len(frames) + 2 * (len(frames) - 1)) * scale, h * scale), (48, 48, 52, 255))
    for i, f in enumerate(frames):
        big = f.convert("RGBA").resize((f.width * scale, f.height * scale), Image.NEAREST)
        out.alpha_composite(big, ((w + 2) * i * scale, 0))
    return out


def _decode_frames(urls: list[str]):
    import io
    from PIL import Image
    from .util import decode_data_url
    return [Image.open(io.BytesIO(decode_data_url(u))).convert("RGBA") for u in urls]


def _asset_preview_url(s, pid: str, aid: str) -> str:
    from .animation import load_frames
    a = s.ws.get_asset(pid, aid)
    return _png_url(_strip([im for _, im in load_frames(s.ws, a)]))


def _with_gate_images(res: dict, want) -> dict:
    if not want:
        return res
    from PIL import Image
    files = []

    def walk(v):
        if isinstance(v, str) and v.lower().endswith(IMAGE_EXT):
            files.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(res.get("outputs"))
    imgs = []
    root = Path(res.get("root") or ".")
    for f in files[:4]:
        fp = Path(f) if Path(f).is_absolute() else root / f
        if fp.is_file():
            with Image.open(fp) as im:
                imgs.append(_png_url(im))
    return {**res, "images": imgs, "image_files": files[:4]}


# ---------------------------------------------------------------- studio, projects, jobs
GUIDE = Path(__file__).resolve().parent / "agent_guide.md"


def guide(topic: str | None = None) -> dict:
    text = GUIDE.read_text(encoding="utf-8")
    parts, cur = {}, "overview"
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            cur = line[3:].strip().split()[0].lower().strip(":")
        parts[cur] = parts.get(cur, "") + line
    if topic:
        if topic not in parts:
            raise StudioError(f"Unknown guide topic {topic}; topics: {sorted(parts)}", code="bad_request")
        return {"topic": topic, "text": parts[topic], "topics": sorted(parts)}
    return {"text": text, "topics": sorted(parts)}


def _studio_url(s, a):
    from . import __version__
    info = getattr(s, "server_info", None) or {}
    url = info.get("url") or f"http://127.0.0.1:{s.cfg.port}/"
    page = a.get("page")
    return {"url": url + (f"#/{page}" if page else ""), "running": bool(info), "version": __version__,
            "workspace": str(s.ws.root)}


def _job_brief(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "kind", "label", "project_id", "status", "progress", "message", "error",
                                  "error_code", "result", "budget", "budget_used", "created_at", "finished_at")}


def _job_status(s, a):
    if not a.get("job"):
        return {"jobs": [_job_brief(j) for j in s.jobs.list(limit=a.get("limit") or 20, project_id=a.get("project"))]}
    wait = min(int(a.get("wait") or 0), 600)
    if wait > 0:
        try:
            return _job_brief(s.jobs.wait(a["job"], timeout=wait))
        except TimeoutError:
            pass
    return _job_brief(s.jobs.get(a["job"]))


def _asset_tag(s, a):
    from .tagging import normalize_tags
    out = []
    for aid in a["assets"]:
        x = s.ws.get_asset(a["project"], aid)
        tags = [t for t in x.get("tags", []) if t not in set(normalize_tags(a.get("remove") or []))]
        x["tags"] = tags + list(a.get("add") or [])
        out.append({"id": aid, "tags": s.ws.save_asset(x)["tags"]})
    return {"assets": out}


def _brief(s, a: dict, preview=False) -> dict:
    out = {k: a.get(k) for k in ("id", "name", "type", "status", "character_id", "tags")}
    out["project_id"] = a.get("project_id")
    if a.get("procedural"):
        out["recipe"] = {k: a["procedural"].get(k) for k in ("builder", "params", "edits")}
    if "animation" in a:
        an = a["animation"]
        out["animation"] = {"frames": len(an["frames"]), "canvas": an["canvas"], "loop": an["loop"]["enabled"]}
    out["versions"] = len(a.get("versions", []))
    out["qa"] = (a.get("qa") or {}).get("deterministic", {}).get("status")
    if a.get("_redo"):
        out["redo"] = a["_redo"]
    if preview:
        out["images"] = [_asset_preview_url(s, a["project_id"], a["id"])]
    return out


# ---------------------------------------------------------------- Pixel Forge
def _forge_builders(s, a):
    from .procedural import available_builders
    from .tagging import builder_tags
    q = (a.get("query") or "").lower().split()
    want = set(a.get("tags") or [])
    out = []
    for k, b in sorted(available_builders(s.cfg).items()):
        tags = [t for t in builder_tags(k) if t not in ("procedural", k)]
        text = " ".join([k, b.DESCRIPTION, *tags]).lower()
        if want - set(tags) or any(w not in text for w in q):
            continue
        out.append({"builder": k, "description": b.DESCRIPTION, "asset_type": b.ASSET_TYPE, "tags": tags,
                    **({"params": b.PARAMS} if a.get("params") or len(q) + len(want) else {})})
    return {"count": len(out), "builders": out,
            "hint": "pass params=true for every builder's parameters; quick edits: " + ", ".join(_edit_keys())}


def _edit_keys():
    from .procedural.edits import DEFAULTS
    return sorted(DEFAULTS)


def _forge_preview(s, a):
    r = s.forge_preview(a["builder"], a.get("params") or {}, a.get("edits") or {})
    frames = _decode_frames(r["frames"])
    return {"builder": a["builder"], "frames": len(frames), "size": r["size"], "durations": r["durations"],
            "loop": r["loop"], "palette": r["palette"], "images": [_png_url(_strip(frames))], "saved": False}


P_ASSET = Param("asset", required=True, help="asset id")
P_PREVIEW = Param("preview", "bool", help="attach a preview image of the result")

OPS += [
    Op("studio_guide", ("studio", "guide"), "How to use the studio as an agent: workflows, review gates, reason codes, "
       "pixel rules, Reference-First. Read this first.",
       [Param("topic", help="one section, e.g. char3d, forge, motion, review, rules")], lambda s, a: guide(a.get("topic"))),
    Op("studio_open_ui", ("studio", "url"), "The studio UI address (MCP: starts the studio if needed and can open the "
       "browser) — send the person there to review.",
       [Param("page", help="e.g. review"), Param("open", "bool", help="open it in the browser (MCP only)")], _studio_url),
    Op("project_list", ("studio", "projects"), "Projects in the workspace.", [],
       lambda s, a: {"projects": [{k: p.get(k) for k in ("id", "name", "game", "default_style", "updated_at")}
                                  for p in s.ws.list_projects()]}),
    Op("project_create", ("studio", "new-project"), "Create a project.",
       [Param("name", required=True), Param("game", default=""), Param("style", choices=("pixel", "hd"), default="pixel")],
       lambda s, a: s.ws.create_project(a["name"], a.get("game") or "", "", a.get("style") or "pixel")),
    Op("job_status", ("studio", "job"), "A background job (optionally wait up to N s for it to finish), or recent jobs.",
       [Param("job"), Param("wait", "int", help="seconds to wait for completion (max 600)"), Param("project"),
        Param("limit", "int")], _job_status),
    Op("job_cancel", ("studio", "cancel-job"), "Cancel a queued or running job.",
       [Param("job", required=True)], lambda s, a: _job_brief(s.jobs.cancel(a["job"]))),
    Op("asset_tag", ("assets", "tag"), "Add / remove search tags (English) on owned or linked assets.",
       [P_PROJECT, Param("assets", "list", required=True), Param("add", "list"), Param("remove", "list")], _asset_tag),
    Op("asset_preview", ("assets", "preview"), "Preview image of an asset (frames side by side, nearest-neighbour scaled).",
       [P_PROJECT, P_ASSET], lambda s, a: {"asset": a["asset"], "images": [_asset_preview_url(s, a["project"], a["asset"])]}),
    Op("asset_versions", ("assets", "versions"), "Version history of an asset (each Forge redo keeps the previous result).",
       [P_PROJECT, P_ASSET], lambda s, a: s.asset_versions(a["project"], a["asset"])),
    Op("asset_restore", ("assets", "restore"), "Restore an earlier version (the current state is kept as a new version first).",
       [P_PROJECT, P_ASSET, Param("version", "int", required=True), P_PREVIEW],
       lambda s, a: _brief(s, s.ws.restore_version(a["project"], a["asset"], a["version"]), a.get("preview"))),
    Op("forge_builders", ("forge", "builders"), "Pixel Forge builders (items, equipment, effects, icons, UI, tiles ...) "
       "matching a query / tags; only builders whose asset sources are mounted.",
       [Param("query", help="words, e.g. 'sword icon'"), Param("tags", "list"), Param("params", "bool", help="include params")],
       _forge_builders),
    Op("forge_preview", ("forge", "preview"), "Render a builder with params + quick edits and return the image; saves nothing.",
       [Param("builder", required=True), Param("params", "json", help="builder params"),
        Param("edits", "json", help='quick edits, e.g. {"hue":120,"outline":1,"speed":1.5}')], _forge_preview),
    Op("forge_create", ("forge", "create"), "Create a Pixel Forge asset in a project from a builder (+ quick edits).",
       [P_PROJECT, Param("builder", required=True), Param("params", "json"), Param("edits", "json"), Param("name"),
        Param("character"), P_PREVIEW],
       lambda s, a: _brief(s, s.procedural(a["project"], a["builder"], a.get("params") or {}, a.get("name"),
                                           a.get("character"), edits=a.get("edits") or None), a.get("preview"))),
    Op("forge_redo", ("forge", "redo"), "Redo a Pixel Forge asset with a patched recipe: same asset id, new version; the "
       "previous result is kept (asset_versions / asset_restore).",
       [P_PROJECT, P_ASSET, Param("patch", "json", required=True,
                                  help='{"params":{...},"edits":{...}} merged into the recipe (null removes a key; '
                                       '"replace":true replaces); call-list assets: {"calls":[...]}'),
        Param("name", help="rename"), Param("note", default="", help="why (e.g. the reviewer's rework note)"), P_PREVIEW],
       lambda s, a: _brief(s, s.forge_redo(a["project"], a["asset"], a["patch"], name=a.get("name"),
                                           note=a.get("note") or ""), a.get("preview"))),
    Op("forge_draw", ("forge", "draw"), "Draw an asset from a pixel-engine call list (first call doc_new; \"$DOC\" = the "
       "new doc id) when no builder fits.",
       [P_PROJECT, Param("calls", "json", required=True), Param("name", required=True),
        Param("type", default="item", help="item | effect | icon | tile | ui ..."), P_PREVIEW],
       lambda s, a: _brief(s, s.draw_calls(a["project"], a["calls"], a["name"], a.get("type") or "item"), a.get("preview"))),
]


# ---------------------------------------------------------------- Motion Studio (2D actions from a reference)
def _motion_create(s, a):
    if bool(a.get("image")) == bool(a.get("description")):
        raise StudioError("Give either image (a reference picture) or description", code="bad_request")
    if a.get("image"):
        c = s.create_character_from_reference(a["project"], a["name"], Path(a["image"]), art_style=a.get("style") or "pixel",
                                              view=a.get("view") or "side", description=a.get("notes") or "")
        return {"character_id": c["id"], "directions": c["directions"], "reference": "locked (uploaded image)"}
    c = s.create_character_from_description(a["project"], a["name"], a["description"], art_style=a.get("style") or "pixel",
                                            view=a.get("view") or "side", visual_style=a.get("notes") or "")
    n = max(1, min(8, int(a.get("count") or 4)))
    job = s.jobs.submit("reference_candidates", {"character_id": c["id"], "provider_id": a.get("provider") or "auto",
                                                 "count": n, "note": ""}, project_id=a["project"], budget=n,
                        label=f"{n} reference candidates via {a.get('provider') or 'codex'}")
    return {"character_id": c["id"], "job": _job_brief(job),
            "next": "a person picks one candidate in the studio (motion_status shows when a reference is locked)"}


def _motion_status(s, a):
    from . import actions as plans
    c = s.ws.get_character(a["project"], a["character"])
    plan = plans.load_plan(s.ws, a["project"], a["character"])
    return {"character": {k: c.get(k) for k in ("id", "name", "art_style", "directions", "description")},
            "reference_locked": bool(c.get("masters")), "candidates": [
                {k: x.get(k) for k in ("id", "status", "direction")} for x in c.get("candidates", [])][-8:],
            "plan": plan}


def _motion_plan(s, a):
    from . import actions as plans
    pid, cid = a["project"], a["character"]
    c = s.ws.get_character(pid, cid)
    plan = plans.load_plan(s.ws, pid, cid)
    if a.get("core"):
        have = {x.get("preset") for x in plan["actions"]}
        plan["actions"] += [{"preset": k, "direction": c["directions"][0]} for k in plans.CORE_ACTIONS if k not in have]
    for item in a.get("add") or []:
        if not isinstance(item, dict):
            raise StudioError("add must be a list of objects", code="bad_request")
        plan["actions"].append({"direction": c["directions"][0], **item})
    if a.get("remove"):
        plan["actions"] = [x for x in plan["actions"] if x.get("id") not in a["remove"]]
    if a.get("settings"):
        plan["settings"] = {**plan.get("settings", {}), **a["settings"]}
    plan.setdefault("language", s.prompt_language(pid))
    return plans.save_plan(s.ws, pid, cid, plan)


def _motion_prompts(s, a):
    if (a.get("method") or "template") == "template":
        return {"plan": s.write_action_prompts(a["project"], a["character"], "template", a.get("actions"), a.get("language"))}
    job = s.jobs.submit("action_prompts", {"character_id": a["character"], "method": "codex", "action_ids": a.get("actions"),
                                           "language": a.get("language")}, project_id=a["project"], label="write prompts with Codex")
    return {"job": _job_brief(job)}


def _motion_generate(s, a, ids=None):
    from . import actions as plans
    plan = plans.load_plan(s.ws, a["project"], a["character"])
    ids = ids or a.get("actions") or [x["id"] for x in plan["actions"]]
    retries = plans.plan_settings(plan)["max_retries"]
    budget = a.get("budget") if a.get("budget") is not None else len(ids) * (1 + retries)
    prov = a.get("provider") or "auto"
    job = s.jobs.submit("batch_actions", {"character_id": a["character"], "action_ids": ids, "provider_id": prov,
                                          "workflow_id": a.get("workflow"), "params": a.get("params") or {}},
                        project_id=a["project"], budget=int(budget), label=f"generate {', '.join(ids)[:60]} via {prov}")
    return {"job": _job_brief(job), "budget": budget}


P_PROVIDER = Param("provider", help="default auto = the generator the person chose for this stage in AI flow (else codex); or codex | comfyui | "
                   "a connection id from flow_status | profile:<id> | mock (labelled test fixture, never art)")
OPS += [
    Op("motion_create", ("motion", "create"), "Motion Studio character from a reference image (locked at once) or a "
       "description (queues reference candidates; a person picks one).",
       [P_PROJECT, Param("name", required=True), Param("image", "path"), Param("description"),
        Param("style", choices=("pixel", "hd"), default="pixel"), Param("view", choices=("side", "top_down"), default="side"),
        Param("notes", default="", help="details the image does not show / visual style"), P_PROVIDER,
        Param("count", "int", help="reference candidates (description only, 1-8)")], _motion_create),
    Op("motion_pick_reference", ("motion", "pick"), "Lock a reference candidate (HUMAN ONLY: a visual choice).",
       [P_PROJECT, P_CHAR, Param("candidate", required=True)],
       lambda s, a: s.pick_reference(a["project"], a["character"], a["candidate"]), human_only=True, mcp=False),
    Op("motion_status", ("motion", "status"), "Character, reference state and action plan (ids, prompts, generated assets).",
       [P_PROJECT, P_CHAR], _motion_status),
    Op("motion_plan", ("motion", "plan"), "Edit the action plan: core=true adds walk/attack/hit; add=[{preset|name, "
       "description, frames, loop, direction}]; remove=[action ids]; settings={target_height, max_retries ...}.",
       [P_PROJECT, P_CHAR, Param("core", "bool"), Param("add", "json"), Param("remove", "list"), Param("settings", "json")],
       _motion_plan),
    Op("motion_prompts", ("motion", "prompts"), "Write the per-action sheet prompts (template = instant; codex = reads "
       "the reference image, queued job).",
       [P_PROJECT, P_CHAR, Param("method", default="template", help="template | codex | auto | a text connection id"), Param("actions", "list"),
        Param("language", choices=("en", "zh-CN"))], _motion_prompts),
    Op("motion_generate_action", ("motion", "generate"), "Generate actions (one sheet per action, cut + cleaned locally) "
       "as a budgeted background job.",
       [P_PROJECT, P_CHAR, Param("actions", "list", help="action ids (default: the whole plan)"), P_PROVIDER,
        Param("workflow"), Param("params", "json"), Param("budget", "int", help="max generation calls")], _motion_generate),
    Op("motion_rerun_action", ("motion", "rerun"), "Generate one action again (new attempt; earlier attempts stay in the "
       "plan's attempts list).",
       [P_PROJECT, P_CHAR, Param("action", required=True), P_PROVIDER, Param("workflow"), Param("params", "json"),
        Param("budget", "int")], lambda s, a: _motion_generate(s, a, [a["action"]])),
]

# ---------------------------------------------------------------- review inbox (accept gate for generated assets)
OPS += [
    Op("submit_for_review", ("review", "submit"), "Put generated assets in the review inbox: a person accepts or reworks "
       "them (rework notes come back through review_queue status=rejected → forge_redo).",
       [P_PROJECT, Param("assets", "list", required=True), Param("note", default="", help="what to look at")],
       lambda s, a: s.request_review(a["project"], a["assets"], a.get("note") or "", by="agent")),
    Op("wait_for_review", ("review", "wait"), "Block until a person decides: a 3D gate (project+character[+gate]), "
       "given assets, or anything awaiting review. Returns the decisions (or timed_out).",
       [Param("project"), Param("character"), Param("gate"), Param("assets", "list"),
        Param("timeout", "int", help="seconds (default 300, max 3600)")],
       lambda s, a: s.wait_for_review(a.get("project"), a.get("character"), a.get("gate"), a.get("assets"),
                                      a.get("timeout") or 300)),
    Op("asset_decide", ("review", "decide"), "Accept or rework a submitted asset (HUMAN ONLY).",
       [P_PROJECT, P_ASSET, Param("decision", required=True, choices=("approved", "rejected")), Param("note", default="")],
       lambda s, a: _brief(s, s.ws.set_decision(a["project"], a["asset"], a["decision"], a.get("note") or "")),
       human_only=True, mcp=False),
]


def _mcp_status(s, a):
    from .mcp import ROOT, install
    info = getattr(s, "server_info", None) or {}
    return {"clients": [install.claude_status(), install.codex_status()],
            "project_file": (ROOT / ".mcp.json").is_file(), "url": info.get("url"),
            "install": "python -m artstudio mcp install --client all",
            "say": "AI Game Art Studio is available locally as an MCP tool (ai-game-art-studio). Call studio_guide first."}


OPS += [Op("mcp_status", ("studio", "mcp"), "Is the MCP server registered with Claude Code / Codex (for the UI).", [],
           _mcp_status, mcp=False)]


# ---------------------------------------------------------------- remix, library, AI flow, environments
def _remix_ops(s, a):
    from .remix import describe_ops
    return {**describe_ops(), "presets": [{k: p.get(k) for k in ("id", "group", "name", "chain")} for p in s.remix_presets()],
            "example": [{"op": "gradient_map", "dark": "#12305e", "mid": "#3f9be0", "light": "#e4fbff"}, {"op": "outline", "width": 1, "color": "#0b1424"}]}


def _chain(s, a) -> list:
    if a.get("preset"):
        p = next((p for p in s.remix_presets() if p["id"] == a["preset"]), None)
        if not p:
            raise StudioError(f"Unknown preset {a['preset']}; see remix_ops", code="bad_request")
        return p["chain"] + (a.get("chain") or [])
    return a.get("chain") or []


def _remix_preview(s, a):
    r = s.remix_preview(a["project"], a["asset"], _chain(s, a))
    return {**{k: r[k] for k in ("durations", "size", "loop", "palette", "source_palette", "notes", "chain")}, "frames": len(r["frames"]),
            "images": [_png_url(_strip(_decode_frames(r["frames"])))], "saved": False}


def _flow_status(s, a):
    o = s.flow.overview()
    return {"routes": o["routes"], "hold": o["hold"], "daily_limit": o["daily_limit"], "provider_limits": o["provider_limits"], "today": o["usage"]["today"],
            "queue": o["queue"], "profiles": [{k: p.get(k) for k in ("id", "name", "provider_id", "workflow_id", "note")} for p in o["profiles"]],
            "generators": [{"id": p["id"], "name": p["name"], "available": p["status"]["available"], "reason": p["status"]["reason"]}
                           for p in s.registry.describe() if p["kind"] in ("image_generation", "test_fixture")], "prompt_writers": o["writers"]}


def _env_status(s, a):
    st = s.envs.status()
    return {"gpu": st["gpu"], "disk": st["disk"], "components": [{k: c.get(k) for k in ("id", "state", "version", "url", "dir")} for c in st["components"]],
            "note": "A person installs environments in the studio: System & settings → Environments."}


P_CHAIN = Param("chain", "json", help='steps, e.g. [{"op":"adjust","hue":40},{"op":"outline"}]; see remix_ops')
P_PRESET = Param("preset", help="ready-made look from remix_ops (applied before chain)")
OPS += [
    Op("remix_ops", ("remix", "ops"), "Remix steps (recolour, outline, glow, motion, layering ...) with parameters, and ready-made looks.", [], _remix_ops),
    Op("remix_preview", ("remix", "preview"), "Apply a chain of steps to an existing asset and return the picture; saves nothing.",
       [P_PROJECT, P_ASSET, P_CHAIN, P_PRESET], _remix_preview),
    Op("remix_create", ("remix", "create"), "Make a new asset from an existing one with a chain of steps (works on linked assets too; the result is an owned "
       "copy that keeps its origin). replace=true changes the asset itself and keeps the old state as a version.",
       [P_PROJECT, P_ASSET, P_CHAIN, P_PRESET, Param("name"), Param("replace", "bool"), P_PREVIEW],
       lambda s, a: _brief(s, s.remix_save(a["project"], a["asset"], _chain(s, a), a.get("name"), bool(a.get("replace"))), a.get("preview"))),
    Op("remix_ai", ("remix", "ai"), "Redraw assets with a generator, following an instruction (budgeted job; frames keep place, size and timing).",
       [P_PROJECT, Param("assets", "list", required=True), Param("prompt", required=True, help="what should change"), P_PROVIDER, Param("workflow"),
        Param("params", "json"), Param("strength", help="0.1 = small change .. 1 = free redraw (default 0.5)"), P_CHAIN, Param("keep_palette", "bool"),
        Param("budget", "int", help="max generation calls (default: one per asset)")],
       lambda s, a: _job_brief(s.jobs.submit("remix_ai", {"asset_ids": a["assets"], "prompt": a["prompt"], "provider_id": a.get("provider") or "auto",
                                                          "workflow_id": a.get("workflow"), "params": a.get("params") or {}, "strength": float(a.get("strength") or 0.5),
                                                          "chain": a.get("chain") or [], "keep_palette": bool(a.get("keep_palette"))},
                                             project_id=a["project"], budget=a.get("budget") or len(a["assets"]), label=f"AI redraw: {a['prompt'][:50]}"))),
    Op("forge_variants", ("forge", "variants"), "Random valid settings around a Pixel Forge builder, for ideas (pictures + the params / edits to create them).",
       [Param("builder", required=True), Param("params", "json"), Param("count", "int", default=6), Param("seed", "int")],
       lambda s, a: (lambda r: {"seed": r["seed"], "variants": [{k: v for k, v in x.items() if k != "thumb"} for x in r["variants"]],
                                "images": [_png_url(_strip(_decode_frames([x["thumb"] for x in r["variants"]])))] if r["variants"] else []})(
           s.forge_variants(a["builder"], a.get("params"), a.get("count") or 6, a.get("seed")))),
    Op("library_batch", ("assets", "batch"), "One change on many assets: tag_add / tag_remove (value = list), favorite, unfavorite, collect / uncollect "
       "(value = collection id), character, type, rename (value may use {name} {n} {nn}), duplicate, copy_to (value = project).",
       [P_PROJECT, Param("action", required=True, choices=("tag_add", "tag_remove", "favorite", "unfavorite", "collect", "uncollect", "character", "type",
                                                         "rename", "duplicate", "copy_to")),
        Param("assets", "list", required=True), Param("value", "json", help="JSON: a string or a list")],
       lambda s, a: s.library.batch(a["project"], a["action"], a["assets"], a.get("value"))),
    Op("library_collections", ("assets", "collections"), "Collections and favourites of a project; with name: create one (assets = first members).",
       [P_PROJECT, Param("name"), Param("assets", "list")],
       lambda s, a: s.library.save_collection(a["project"], a["name"], None, a.get("assets")) if a.get("name") else s.library.get(a["project"])),
    Op("trash_restore", ("assets", "untrash"), "Assets in the trash; with keys: put them back.", [Param("project"), Param("keys", "list")],
       lambda s, a: s.library.trash_restore(a["keys"]) if a.get("keys") else s.library.trash_list(a.get("project"))),
    Op("flow_status", ("studio", "flow"), "AI flow: which generator each stage uses, limits, today's calls, queue, available generators.", [], _flow_status),
    Op("env_status", ("studio", "envs"), "Local AI environments (ComfyUI, TripoSR): installed, running, GPU, disk.", [], _env_status),
]
from . import ops_studio  # noqa: E402  (needs the helpers above)

OPS += ops_studio.OPS
for _o in OPS:          # decisions of a person: agents may only take them after the person allowed it
    if _o.human_only:
        _o.mcp, _o.perm = True, "settings" if _o.name.startswith("source_") else "review"
BY_NAME = {o.name: o for o in OPS}


def coerce(op: Op, raw: dict) -> dict:
    """Validate/convert raw values (strings from argv or JSON from HTTP) into handler arguments."""
    out = {}
    for p in op.params:
        v = raw.get(p.name)
        if v is None or v == "" or v == []:
            if p.required:
                raise StudioError(f"Missing parameter: {p.name}", code="bad_request")
            if p.default is not None:
                out[p.name] = p.default
            continue
        if p.type == "int":
            v = int(v)
        elif p.type == "list" and isinstance(v, list) and len(v) == 1 and isinstance(v[0], str) and "," in v[0]:
            v = [x for x in v[0].split(",") if x]
        elif p.type == "bool":
            v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        elif p.type == "json" and isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                if p.name not in ("value", "a", "b"):       # a plain word is fine here (library_batch, skill sources)
                    raise StudioError(f"{p.name} must be JSON", code="bad_request") from None
        elif p.type == "list" and isinstance(v, str):
            v = [x for x in v.replace(",", " ").split() if x]
        if p.choices and v not in p.choices:
            raise StudioError(f"{p.name} must be one of {list(p.choices)}", code="bad_request")
        out[p.name] = v
    return out


def call(studio, name: str, raw: dict, *, human: bool = False):
    op = BY_NAME.get(name)
    if not op:
        raise StudioError(f"Unknown operation {name}", code="bad_request")
    if (op.human_only or op.perm) and not human and not (op.perm and studio.flow.rights().get(op.perm)):
        if not op.human_only:
            raise StudioError(f"{name} needs the permission '{op.perm}'. The person can allow it in the studio: AI flow → Agent access.", code="agent_not_allowed")
        raise StudioError(f"{name} is a human decision (use the studio UI, or the CLI with --i-am-human). The person can hand it over under AI flow → Agent access",
                          code="human_only")
    args = coerce(op, raw)
    for p in op.params:
        if p.human_only and args.get(p.name) and not human and not studio.flow.rights()["settings"]:
            raise StudioError(f"{name} --{p.name} is a human decision (studio UI, or the CLI with --i-am-human)",
                              code="human_only")
    return op.handler(studio, args)


def describe(include_human: bool = True) -> list[dict]:
    return [{"name": o.name, "cli": " ".join(o.cli), "summary": o.summary, "human_only": o.human_only, "mcp": o.mcp, "perm": o.perm,
             "params": [{"name": p.name, "type": p.type, "required": p.required, "help": p.help, "human_only": p.human_only,
                         **({"choices": list(p.choices)} if p.choices else {}),
                         **({"default": p.default} if p.default is not None else {})} for p in o.params]}
            for o in OPS if include_human or not o.human_only]


def add_cli(sub) -> None:
    """Add `<group> <command>` subparsers for every op (argparse)."""
    groups: dict[str, Any] = {}
    for op in OPS:
        g, cmd = op.cli
        if g not in groups:
            gp = sub.add_parser(g, help={"char3d": "3D character pipeline (concept -> 3D -> sprites) with review gates",
                                         "assets": "asset manager: mounted sources, owned + linked assets",
                                         "studio": "agent guide, UI address, projects, jobs",
                                         "forge": "Pixel Forge: builders, preview, create, redo (versions), draw",
                                         "motion": "Motion Studio: reference -> action plan -> prompts -> sheets",
                                         "review": "review inbox: submit assets, wait for decisions",
                                         "remix": "make new assets out of existing ones",
                                         "skill": "combine basic skills into new ones", "picture": "pictures from words, pictures to 3D",
                                         "mcp": "MCP server for agents"}.get(g, g))
            groups[g] = gp.add_subparsers(dest="op_cmd", required=True)
        sp = groups[g].add_parser(cmd, help=op.summary, description=op.summary)
        sp.set_defaults(op_name=op.name)
        for p in op.params:
            flag = "--" + p.name.replace("_", "-")
            kw = {"dest": "op_" + p.name, "help": p.help or None}
            if p.type == "bool":
                sp.add_argument(flag, action="store_true", **kw)
            elif p.type == "list":
                sp.add_argument(flag, nargs="*", **kw)
            else:
                sp.add_argument(flag, required=p.required, choices=p.choices, **kw)
        if op.human_only or op.perm or any(p.human_only for p in op.params):
            sp.add_argument("--i-am-human", action="store_true", dest="op_human",
                            help="confirm that a person made this decision (agents must not set this)")


def run_cli(studio, args) -> Any:
    raw = {k[3:]: v for k, v in vars(args).items() if k.startswith("op_") and k not in ("op_name", "op_cmd", "op_human")}
    return call(studio, args.op_name, raw, human=bool(getattr(args, "op_human", False)))
