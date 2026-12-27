"""Operations that complete the agent surface: everything the studio's pages can do, for CLI + HTTP + MCP.

Loaded by ``ops.py``. ``perm`` names the permission an agent needs (``flow.AGENT_RIGHTS``; the person switches them on the
Agent access page). Keys can never be read or set by an agent. ``tests/test_easy.py`` checks that every changing UI route has
an operation here or a stated reason why not (``UI_ONLY``).
"""
from __future__ import annotations

from pathlib import Path

from .ops import (P_ASSET, P_CHAR, P_CHAIN, P_PREVIEW, P_PRESET, P_PROJECT, P_PROVIDER, Op, Param, _brief, _decode_frames, _job_brief, _png_url, _strip, _chain)
from .util import StudioError

P_JOB = Param("job", required=True, help="job id")
P_ASSETS = Param("assets", "list", required=True, help="asset ids")

# UI routes without an operation, and why
UI_ONLY = {
    "/api/settings/pick-folder": "opens a window", "/api/config/assets-local/pick": "opens a window", "/api/config/assets-local": "file access of the computer",
    "/api/connections/hf-token": "keys", "/api/envs/adopt": "chooses a program on this computer", "/api/projects/P/easy/upload": "motion_create / prop_3d / asset_import take files",
    "/api/projects/P/knight-sample": "demo data", "/api/projects/P/characters/C/masters/D/unlock": "character_master replaces a master", "/api/projects/P/assets/A/visual-review": "asset_visual_review",
}


# ---------------------------------------------------------------- helpers
def _pre(s, pid, a, preview):
    return _brief(s, s.ws.get_asset(pid, a if isinstance(a, str) else a["id"]), preview)


def _route(name: str, body: dict, **m):
    """The function behind a UI route, for actions whose checks live there."""
    from .server import app
    fn = getattr(app, name)
    return lambda s: fn(s, None, m, {}, body)


def _file(p) -> str:
    f = Path(p)
    if not f.is_file():
        raise StudioError(f"File not found: {p}", code="not_found")
    return str(f)


def _asset_get(s, a):
    d = s.ws.get_asset(a["project"], a["asset"])
    an = d.get("animation") or {}
    return {**_brief(s, d, a.get("preview")), "frames": [{"index": i, **{k: f.get(k) for k in ("duration_ms", "status", "phase", "origin")}} for i, f in enumerate(an.get("frames", []))],
            "pivot": an.get("pivot"), "events": an.get("events"), "loop": an.get("loop"), "layers": an.get("layers"), "direction": an.get("direction"), "anim_name": an.get("name"),
            "params": d.get("params") or an.get("params"), "issues": (d["qa"].get("deterministic") or {}).get("issues"), "derived_from": d.get("derived_from"), "skill": d.get("skill"),
            "remix": d.get("remix"), "prompt": d.get("prompt"), "review": (d["qa"].get("manual") or {})}


def _asset_list(s, a):
    lst = s.ws.list_assets(a["project"], character_id=a.get("character"))
    words = [w.lower() for w in (a.get("query") or "").split()]
    want = set(a.get("tags") or [])
    out = []
    for x in lst:
        hay = f"{x['name']} {x['type']} {' '.join(x.get('tags', []))}".lower()
        if all(w in hay for w in words) and want <= set(x.get("tags", [])) and a.get("type") in (None, x["type"]) and a.get("status") in (None, x["status"]):
            out.append({k: x.get(k) for k in ("id", "name", "type", "status", "tags", "character_id")})
    n, at = min(200, a.get("limit") or 60), a.get("offset") or 0
    return {"total": len(out), "assets": out[at:at + n]}


def _pixels(s, a):
    """edits: [{"frame": 0, "pixels": [[x, y, "#rrggbb" | null], …]}]; null = erase."""
    from .animation import frame_path
    from .remix import rgb
    from .animation import save_frame_edits
    from .qa import check_asset
    from PIL import Image
    asset = s.ws.get_asset(a["project"], a["asset"])
    s.ws.require_owned(asset)
    fr, edits = asset["animation"]["frames"], []
    for e in a["edits"]:
        i = int(e.get("frame", 0))
        if not 0 <= i < len(fr):
            raise StudioError("Frame index out of range")
        with Image.open(frame_path(s.ws, asset, fr[i])) as f:
            im = f.convert("RGBA")
        for p in e.get("pixels") or []:
            x, y, c = int(p[0]), int(p[1]), p[2]
            if not (0 <= x < im.width and 0 <= y < im.height):
                raise StudioError(f"Pixel {x},{y} is outside {im.width}×{im.height}", code="bad_request")
            im.putpixel((x, y), (0, 0, 0, 0) if c is None else (*(int(v) for v in rgb(c)), 255))
        edits.append({"index": i, "image": im})
    asset = save_frame_edits(s.ws, asset, edits)
    check_asset(s.ws, asset)
    return _pre(s, a["project"], asset, a.get("preview", True))


def _replace_frame(s, a):
    from .animation import replace_frame
    from .qa import check_asset
    from PIL import Image
    with Image.open(_file(a["image"])) as f:
        x = replace_frame(s.ws, s.ws.get_asset(a["project"], a["asset"]), int(a["frame"]), f.convert("RGBA"), origin="manual")
    check_asset(s.ws, x)
    return _pre(s, a["project"], x, a.get("preview"))


def _frames(s, a):
    from .animation import edit_frames
    x = s.ws.get_asset(a["project"], a["asset"])
    for st in a["edits"] if isinstance(a["edits"], list) else [a["edits"]]:
        st = dict(st)
        x = edit_frames(s.ws, x, st.pop("op", ""), **st)
    return _pre(s, a["project"], x, a.get("preview"))


def _import(s, a):
    files = [_file(p) for p in a["files"]]
    o = {k: v for k, v in (a.get("options") or {}).items() if k in ("mode", "slicing", "background", "normalize", "video", "anim_name", "direction", "character_id", "template", "depixelate_block", "fps")}
    if files[0].endswith(".recipe"):
        return {"job": _job_brief(s.jobs.submit("replay_recipe", {"recipe": files[0], "name": a.get("name") or Path(files[0]).stem}, project_id=a["project"], label="import recipe"))}
    return {"job": _job_brief(s.jobs.submit("import", {"path": files[0], "extra_files": files[1:], "name": (a.get("name") or Path(files[0]).stem)[:100], **o}, project_id=a["project"],
                                            label=f"import {Path(files[0]).name}"))}


def _export(s, a):
    kw = {"asset_ids": a["assets"], "name": a.get("name") or "export", **{k: v for k, v in (a.get("options") or {}).items() if k in ("formats", "preview_scale", "trim", "padding", "extrude", "max_atlas", "pot", "character_id")}}
    j = s.jobs.submit("export", kw, project_id=a["project"], label=f"export {kw['name']}")
    if a.get("wait", True):
        try:
            j = s.jobs.wait(j["id"], timeout=300)
        except TimeoutError:
            pass
    out = _job_brief(j)
    r = j.get("result") or {}
    if r.get("export_id"):
        out["folder"] = str(s.ws.project_dir(a["project"]) / "exports" / r["export_id"])
    return out


def _char_get(s, a):
    c = _route("api_char", {}, pid=a["project"], cid=a["character"])(s)
    if not a.get("preview"):
        return c
    from PIL import Image
    d = s.ws.project_dir(a["project"]) / "characters" / a["character"]
    ims = []
    for x in [*(c.get("masters") or {}).values(), *c.get("candidates", [])]:
        f = d / str((x or {}).get("file") or "")
        if f.is_file() and len(ims) < 8:
            with Image.open(f) as im:
                ims.append(_png_url(im, 512))
    return {**c, "images": ims}


def _settings_set(s, a):
    from .settings import BY_KEY, apply
    for k in a["values"]:
        x = BY_KEY.get(k)
        if x is not None and (x.type in ("exe", "dir") or x.group == "network" or k == "envs.comfyui_args"):
            raise StudioError(f"{k} decides which programs and download servers this computer uses; a person changes it in the settings", code="human_only")
    return apply(s, a["values"])


def _connection_save(s, a):
    from . import connections
    if any(k in a["connection"] for k in ("key", "api_key", "token")):
        raise StudioError("Keys are typed by the person in the studio (Connections), never passed by an agent", code="human_only")
    return connections.public(connections.save(s, a["connection"], None))


def _model(s, a):
    return {"job": _job_brief(s.envs.download_model(catalog=a.get("catalog"), url=a.get("url"), folder=a.get("folder"), filename=None, allow_pickle=False))}


def _skill_spec(s, a):
    from . import skill
    if a.get("spec"):
        return a["spec"]
    if a.get("combo"):
        c = next((c for c in skill.COMBOS if c["id"] == a["combo"]), None)
        if not c:
            raise StudioError(f"Unknown combo {a['combo']}; see skill_recipes", code="bad_skill")
        return skill.compose(c["recipe"], c["a"], c["b"], {**c["options"], **(a.get("options") or {})})
    if not (a.get("recipe") and a.get("a") and a.get("b")):
        raise StudioError("Give combo, or recipe + a + b, or a full spec", code="bad_skill")

    def src(v):
        if isinstance(v, dict):
            return v
        from .procedural import BUILDERS
        return {"builder": v, "params": {}} if v in BUILDERS else {"asset": v}
    return skill.compose(a["recipe"], src(a["a"]), src(a["b"]), a.get("options"), a.get("look_a"), a.get("look_b"))


def _skill_show(s, a):
    r = s.skill_preview(a["project"], _skill_spec(s, a))
    return {"spec": r["spec"], "frames": len(r["frames"]), **{k: r[k] for k in ("size", "total", "hit", "hit_frame", "tracks", "notes")}, "images": [_png_url(_strip(_decode_frames(r["frames"])))], "saved": False}


def _skill_change(s, a):
    if not a.get("spec") and not a.get("clips") and not a.get("options"):
        raise StudioError("Give spec, clips or options", code="bad_skill")
    old = s.ws.get_asset(a["project"], a["asset"]).get("skill")
    if not old:
        raise StudioError("This asset was not made in the skill composer", code="bad_skill")
    spec = a.get("spec") or old
    if a.get("options"):
        r = old.get("recipe")
        if not r:
            raise StudioError("This skill was edited by hand; change its clips instead", code="bad_skill")
        from .skill import compose
        spec = compose(r["id"], r["a"], r["b"], {**r["options"], **a["options"]}, r.get("look_a"), r.get("look_b"))
    if a.get("clips"):
        by = {c["id"]: c for c in a["clips"]}
        unknown = set(by) - {c["id"] for c in spec["clips"]}
        if unknown:
            raise StudioError(f"Unknown clip {sorted(unknown)}; clips: {[c['id'] for c in spec['clips']]}", code="bad_skill")
        spec = {**spec, "clips": [{**c, **by.get(c["id"], {})} for c in spec["clips"]]}
    return _pre(s, a["project"], s.skill_save(a["project"], spec, a.get("name"), a["asset"]), a.get("preview", True))


def _draw(s, a):
    j = s.easy_submit(a["project"], {**{k: a.get(k) for k in ("text", "kind", "style", "quality", "count", "model", "base", "change", "avoid", "seed", "english")}, "painter": a.get("provider")})
    if a.get("wait"):
        try:
            j = s.jobs.wait(j["id"], timeout=min(600, int(a["wait"])))
        except TimeoutError:
            pass
    out = _job_brief(j)
    pics = (j.get("result") or {}).get("pictures") or []
    return {**out, "images": _pics(s, a["project"], pics)} if pics else out


def _pics(s, pid, ids):
    from PIL import Image
    out = []
    for i in ids[:6]:
        with Image.open(s.easy_picture(pid, i)[1]) as im:
            im = im.convert("RGBA")
            im.thumbnail((512, 512))
            out.append(_png_url(im))
    return out


def _draw_list(s, a):
    lst = s.easy_list(a["project"])["pictures"][:min(60, a.get("limit") or 20)]
    ids = a.get("show") or []
    return {"pictures": [{k: p.get(k) for k in ("id", "kind", "style", "text", "english", "model", "seed", "size", "kept", "at", "is_test_fixture")} for p in lst], **({"images": _pics(s, a["project"], ids)} if ids else {})}


def _prop(s, a):
    p = {k: a[k] for k in ("asset", "mesh_from", "name", "views", "size", "pitch", "start", "resolution") if a.get(k) is not None}
    if a.get("picture"):
        p["image"] = str(s.easy_picture(a["project"], a["picture"])[1])
    elif a.get("image"):
        p["image"] = _file(a["image"])
    if not any(k in p for k in ("asset", "image", "mesh_from")):
        raise StudioError("Give asset, picture, image or mesh_from", code="bad_request")
    if not p.get("mesh_from") and s.envs.tripo_state()["state"] != "ready":
        raise StudioError("TripoSR is not installed yet (env_install component=triposr)", code="triposr_missing")
    return {"job": _job_brief(s.jobs.submit("prop3d", p, project_id=a["project"], label=f"3D: {p.get('name') or p.get('asset') or 'picture'}"))}


def _rerun_params(a):
    b = a.get("budget")
    return a.get("params") or {}, None if b is None else int(b)


def _tools(s, a):
    from .ops import OPS
    q = (a.get("query") or "").lower().split()
    out = []
    for o in OPS:
        hay = f"{o.name} {o.summary}".lower()
        if o.mcp and all(w in hay for w in q):
            out.append({"name": o.name, "what": o.summary, "args": {p.name: (p.type + ("!" if p.required else "") + (f" {list(p.choices)}" if p.choices else "") + (f" — {p.help}" if p.help else "")) for p in o.params},
                        **({"needs": o.perm} if o.perm else {})})
    return {"count": len(out), "tools": out[:60]}


def _call(s, a):
    from .ops import BY_NAME, call
    op = BY_NAME.get(a["tool"])
    if not op or not op.mcp or a["tool"] in ("studio_call", "studio_guide", "studio_open_ui"):
        raise StudioError(f"Unknown tool {a['tool']}; find names with studio_tools", code="bad_request")
    return call(s, a["tool"], a.get("args") or {}, human=False)


OPS = [
    # ---------------------------------------------------------------- finding tools (enough for clients with a small tool limit)
    Op("studio_tools", ("studio", "tools"), "Find operations by words (name, purpose, arguments). Use with studio_call when your client shows only the core tools.",
       [Param("query", help="e.g. 'skill', 'frame', 'export'")], _tools),
    Op("studio_call", ("studio", "call"), "Run any operation found with studio_tools.", [Param("tool", required=True), Param("args", "json")], _call),
    Op("agent_rights", ("studio", "rights"), "What the person allows agents to do here (delete, run, install, settings, review, purge).", [],
       lambda s, a: {"rights": s.flow.rights(), "change": "Only the person can change this: AI flow → Agent access."}),

    # ---------------------------------------------------------------- skill composer
    Op("skill_recipes", ("skill", "recipes"), "Skill composer: recipes (A strikes → B spreads, A flies → B bursts, charge → release, fusion, trail, rain) with options, ready-made combos, usable effect builders, clip fields.",
       [], lambda s, a: __import__("artstudio.skill", fromlist=["describe"]).describe()),
    Op("skill_preview", ("skill", "preview"), "Combine basic skills into a new one and return the picture; saves nothing. E.g. recipe=strike_spread a=lightning_strike b=lava_burn: lightning hits, the ground turns to lava.",
       [P_PROJECT, Param("combo", help="a ready-made combo id"), Param("recipe"), Param("a", "json", help="first skill: builder id, asset id or {\"builder\",\"params\"}"), Param("b", "json", help="second skill"),
        Param("options", "json", help="recipe options"), Param("look_a", help="remix look for A, e.g. ice"), Param("look_b"), Param("spec", "json", help="full timeline {clips:[…]} instead of a recipe")], _skill_show),
    Op("skill_create", ("skill", "create"), "Like skill_preview, but saves the new skill as an effect asset (its timeline stays editable with skill_change).",
       [P_PROJECT, Param("name", required=True), Param("combo"), Param("recipe"), Param("a", "json"), Param("b", "json"), Param("options", "json"), Param("look_a"), Param("look_b"), Param("spec", "json"), P_PREVIEW],
       lambda s, a: _brief(s, s.skill_save(a["project"], _skill_spec(s, a), a["name"]), a.get("preview"))),
    Op("skill_change", ("skill", "change"), "Change a composed skill (old state kept as a version): options={…} rebuilds from its recipe; clips=[{id, start, x, scale …}] patches single clips; spec replaces the timeline.",
       [P_PROJECT, P_ASSET, Param("options", "json"), Param("clips", "json"), Param("spec", "json"), Param("name"), P_PREVIEW], _skill_change),

    # ---------------------------------------------------------------- pictures from words, 3D
    Op("draw", ("picture", "new"), "Draw a game picture from one sentence (Chinese or English) with the local ComfyUI or a connected service; settings are chosen for the model. base = change an earlier picture.",
       [P_PROJECT, Param("text", required=True), Param("kind", choices=("item", "character", "monster", "building", "scene", "icon")), Param("style", choices=("pixel", "cartoon", "anime", "painted", "realistic", "lowpoly")),
        Param("quality", choices=("quick", "normal", "fine")), Param("count", "int", help="1-4"), Param("base", help="picture id to change"), Param("change", choices=("little", "medium", "much")), Param("avoid"),
        Param("english", help="exact words for Stable Diffusion models"), Param("model"), Param("seed", "int"), P_PROVIDER, Param("wait", "int", help="seconds to wait for the result (max 600)")], _draw),
    Op("draw_list", ("picture", "list"), "Pictures drawn so far; show = picture ids to look at.", [P_PROJECT, Param("limit", "int"), Param("show", "list")], _draw_list),
    Op("draw_keep", ("picture", "keep"), "Turn a drawn picture into a game asset (cut out, sized, few colours) or, as=character, into a Motion Studio character.",
       [P_PROJECT, Param("picture", required=True), Param("as", choices=("asset", "character"), default="asset"), Param("name"), Param("cut", "bool", help="remove the background"), Param("size", "int", help="height in px, e.g. 64"),
        Param("colors", "int"), P_PREVIEW],
       lambda s, a: s.easy_character(a["project"], a["picture"], a.get("name")) if a.get("as") == "character" else
       _brief(s, s.easy_keep(a["project"], a["picture"], a.get("name"), cut=a.get("cut"), size=a.get("size") or 0, colors=a.get("colors") or 32), a.get("preview"))),
    Op("draw_delete", ("picture", "delete"), "Delete drawn pictures that were not kept.", [P_PROJECT, Param("pictures", "list", required=True)], lambda s, a: s.easy_delete(a["project"], a["pictures"]), perm="purge"),
    Op("prop_3d", ("picture", "3d"), "Picture or asset → 3D shape (TripoSR) → sprites from all sides; the 3D model stays with the asset. mesh_from = draw an existing model again.",
       [P_PROJECT, Param("asset"), Param("picture", help="id from draw_list"), Param("image", "path"), Param("mesh_from"), Param("name"), Param("views", "int", help="1-32, default 8"), Param("size", "int"),
        Param("pitch", "int"), Param("start", "int"), Param("resolution", "int")], _prop),
    Op("live_status", ("studio", "live"), "What is running right now: step, speed, time left, graphics card, ComfyUI queue, waiting jobs.", [Param("picture", "bool", help="attach the live preview")],
       lambda s, a: _live(s, a)),

    # ---------------------------------------------------------------- projects
    Op("project_update", ("studio", "edit-project"), "Change project settings (name, game, genre, default_style, prompt_language …).", [P_PROJECT, Param("values", "json", required=True)],
       lambda s, a: s.ws.update_project(a["project"], a["values"])),
    Op("project_delete", ("studio", "delete-project"), "Move a project to the trash.", [P_PROJECT, Param("confirm", required=True, help="the project id again")],
       lambda s, a: _route("api_delete_project", {"confirm": a["confirm"]}, pid=a["project"])(s), perm="delete"),

    # ---------------------------------------------------------------- assets
    Op("asset_list", ("assets", "find"), "Search the assets of a project.", [P_PROJECT, Param("query"), Param("type"), Param("tags", "list"), Param("status"), Param("character"), Param("limit", "int"), Param("offset", "int")], _asset_list),
    Op("asset_get", ("assets", "details"), "Everything about one asset: frames, timing, pivot, events, layers, checks, origin.", [P_PROJECT, P_ASSET, P_PREVIEW], _asset_get),
    Op("asset_import", ("assets", "import"), "Import image / GIF / sheet / video / .recipe files.", [P_PROJECT, Param("files", "list", required=True, help="absolute paths"), Param("name"),
       Param("options", "json", help='{"mode","slicing","background","fps","anim_name","direction","character_id" …}')], _import),
    Op("asset_export", ("assets", "pack"), "Export assets for a game engine (sheets + JSON, GIF …); returns the folder.", [P_PROJECT, P_ASSETS, Param("name"),
       Param("options", "json", help='{"formats":[…],"trim","padding","max_atlas","pot" …}'), Param("wait", "bool", default=True)], _export),
    Op("export_list", ("assets", "exports"), "Earlier exports of a project.", [P_PROJECT], lambda s, a: {"exports": _route("api_exports", {}, pid=a["project"])(s)}),
    Op("asset_edit", ("assets", "edit"), "Rename or reassign: name, type, tags, character_id, direction, anim_name.", [P_PROJECT, P_ASSET, Param("values", "json", required=True)],
       lambda s, a: _brief(s, _route("api_meta", a["values"], pid=a["project"], aid=a["asset"])(s))),
    Op("asset_delete", ("assets", "delete"), "Move assets to the trash (trash_restore brings them back).", [P_PROJECT, P_ASSETS],
       lambda s, a: s.library.batch(a["project"], "delete", a["assets"]), perm="delete"),
    Op("asset_move", ("assets", "move"), "Move assets to another project.", [P_PROJECT, P_ASSETS, Param("to", required=True, help="project id")],
       lambda s, a: s.library.batch(a["project"], "move_to", a["assets"], a["to"]), perm="delete"),
    Op("asset_frames", ("assets", "frames"), "Frame edits: [{op: move|duplicate|delete|duration|durations|fps|reject|restore|loop|pivot|events|phase|reorder, index, to, duration_ms, fps, enabled, order …}].",
       [P_PROJECT, P_ASSET, Param("edits", "json", required=True), P_PREVIEW], _frames),
    Op("asset_pixels", ("assets", "pixels"), 'Paint single pixels: [{"frame":0,"pixels":[[x,y,"#ff0000"],[x,y,null]]}] (null erases). Undo with asset_pixels_clear.', [P_PROJECT, P_ASSET, Param("edits", "json", required=True), P_PREVIEW], _pixels),
    Op("asset_pixels_clear", ("assets", "unpaint"), "Remove the hand-painted changes of a frame.", [P_PROJECT, P_ASSET, Param("frame", "int", required=True)],
       lambda s, a: _pre(s, a["project"], _route("api_pixels_clear", {"index": a["frame"]}, pid=a["project"], aid=a["asset"])(s), True)),
    Op("asset_replace_frame", ("assets", "replace-frame"), "Put an image file in place of a frame.", [P_PROJECT, P_ASSET, Param("frame", "int", required=True), Param("image", "path", required=True), P_PREVIEW], _replace_frame),
    Op("asset_regenerate_frame", ("assets", "redraw-frame"), "Generate one frame again (AI, budgeted job).", [P_PROJECT, P_ASSET, Param("frame", "int", required=True), Param("note", default=""), P_PROVIDER, Param("workflow"), Param("params", "json")],
       lambda s, a: _job_brief(_route("api_regenerate", {"index": a["frame"], "note": a.get("note") or "", "provider_id": a.get("provider"), "workflow_id": a.get("workflow"), "params": a.get("params") or {}}, pid=a["project"], aid=a["asset"])(s))),
    Op("asset_reprocess", ("assets", "reprocess"), "Clean the source frames again with other settings (background, palette, scale …).", [P_PROJECT, P_ASSET, Param("params", "json", required=True), P_PREVIEW],
       lambda s, a: _pre(s, a["project"], _route("api_reprocess", {"params": a["params"]}, pid=a["project"], aid=a["asset"])(s), a.get("preview"))),
    Op("asset_recut", ("assets", "recut"), "Cut a generated action sheet again (no new generation).", [P_PROJECT, P_ASSET, Param("settings", "json"), P_PREVIEW],
       lambda s, a: _pre(s, a["project"], _route("api_recut", {"settings": a.get("settings") or {}}, pid=a["project"], aid=a["asset"])(s), a.get("preview"))),
    Op("asset_attach_effect", ("assets", "attach"), "Attach an effect to a character animation, timed to an event (e.g. hit).", [P_PROJECT, P_ASSET, Param("effect", required=True, help="effect asset id"), Param("event"), Param("x", "int"), Param("y", "int"), Param("start_ms", "int")],
       lambda s, a: _pre(s, a["project"], s.hybrid(a["project"], a["asset"], a["effect"], a.get("event") or None, (a.get("x") or 0, a.get("y") or 0), a.get("start_ms") or 0), True)),
    Op("asset_check", ("assets", "check"), "Run the technical checks again.", [P_PROJECT, P_ASSET], lambda s, a: _route("api_qa", {}, pid=a["project"], aid=a["asset"])(s)),
    Op("asset_visual_review", ("assets", "look"), "Record what you see in an asset (findings as JSON); not an approval.", [P_PROJECT, P_ASSET, Param("findings", "json", required=True), Param("notes", default="")],
       lambda s, a: _route("api_visual", {"findings": a["findings"], "notes": a.get("notes") or "", "reviewer": "agent"}, pid=a["project"], aid=a["asset"])(s)["qa"]["visual"]),
    Op("asset_replay", ("assets", "replay"), "Build a Pixel Forge asset again from its recipe, as a new asset.", [P_PROJECT, P_ASSET], lambda s, a: _job_brief(_route("api_replay", {}, pid=a["project"], aid=a["asset"])(s))),
    Op("remix_batch", ("remix", "batch"), "One look or chain on many assets (job).", [P_PROJECT, P_ASSETS, P_CHAIN, P_PRESET, Param("replace", "bool")],
       lambda s, a: _job_brief(s.jobs.submit("remix", {"asset_ids": a["assets"], "chains": [{"name": a.get("preset") or "", "chain": __import__("artstudio.remix", fromlist=["normalize_chain"]).normalize_chain(_chain(s, a))}],
                                                       "replace": bool(a.get("replace"))}, project_id=a["project"], label=f"remix {len(a['assets'])}"))),
    Op("remix_save_look", ("remix", "save-look"), "Keep a chain as a named look; delete = remove one of your own looks.", [Param("name"), P_CHAIN, Param("delete", help="look id")],
       lambda s, a: s.delete_remix_preset(a["delete"]) if a.get("delete") else s.save_remix_preset(a.get("name"), a.get("chain"))),

    # ---------------------------------------------------------------- library
    Op("collection_delete", ("assets", "drop-collection"), "Delete a collection (its assets stay).", [P_PROJECT, Param("collection", required=True)], lambda s, a: s.library.delete_collection(a["project"], a["collection"])),
    Op("search_save", ("assets", "save-search"), "Save a library search.", [P_PROJECT, Param("name", required=True), Param("filters", "json")], lambda s, a: s.library.save_search(a["project"], a["name"], a.get("filters"))),
    Op("asset_duplicates", ("assets", "duplicates"), "Assets with the same pixels.", [P_PROJECT], lambda s, a: s.library.duplicates(a["project"])),
    Op("storage_status", ("studio", "storage"), "Disk use of the workspace.", [], lambda s, a: s.library.storage()),
    Op("storage_cleanup", ("studio", "cleanup"), "Delete caches and leftovers.", [Param("what", "list", required=True)], lambda s, a: s.library.cleanup(a["what"]), perm="purge"),
    Op("trash_purge", ("assets", "purge"), "Delete trashed assets for good.", [Param("keys", "list", required=True)], lambda s, a: s.library.trash_purge(a["keys"]), perm="purge"),

    # ---------------------------------------------------------------- characters
    Op("character_list", ("motion", "characters"), "Characters of a project.", [P_PROJECT], lambda s, a: {"characters": [{k: c.get(k) for k in ("id", "name", "art_style", "directions", "description")} for c in s.ws.list_characters(a["project"])]}),
    Op("character_get", ("motion", "character"), "A character with candidates, locked references and animations.", [P_PROJECT, P_CHAR, P_PREVIEW], _char_get),
    Op("character_create", ("motion", "new-character"), "Empty character (motion_create makes one from a picture or a description).", [P_PROJECT, Param("name", required=True), Param("values", "json", help="direction_mode, art_style, description …")],
       lambda s, a: _route("api_create_char", {**(a.get("values") or {}), "name": a["name"]}, pid=a["project"])(s)),
    Op("character_update", ("motion", "edit-character"), "Change a character (name, description, art_style …).", [P_PROJECT, P_CHAR, Param("values", "json", required=True)], lambda s, a: s.ws.update_character(a["project"], a["character"], a["values"])),
    Op("character_image", ("motion", "add-image"), "Add a reference picture as a candidate.", [P_PROJECT, P_CHAR, Param("image", "path", required=True), Param("direction", default="primary"), Param("note", default="")],
       lambda s, a: s.ws.add_character_image(a["project"], a["character"], Path(_file(a["image"])), "candidate", a.get("direction") or "primary", a.get("note") or "")),
    Op("character_frame_candidate", ("motion", "frame-candidate"), "Use a frame of an animation as a reference candidate.", [P_PROJECT, P_CHAR, P_ASSET, Param("frame", "int", required=True), Param("direction", default="primary")],
       lambda s, a: _route("api_frame_candidate", {"asset_id": a["asset"], "index": a["frame"], "direction": a.get("direction") or "primary"}, pid=a["project"], cid=a["character"])(s)),
    Op("character_candidates", ("motion", "candidates"), "Generate more reference candidates (budgeted job).", [P_PROJECT, P_CHAR, Param("count", "int"), Param("description"), Param("note", default=""), P_PROVIDER, Param("workflow"), Param("params", "json")],
       lambda s, a: _job_brief(_route("api_char_ref_candidates", {"count": a.get("count") or 4, "description": a.get("description"), "note": a.get("note") or "", "provider_id": a.get("provider"), "workflow_id": a.get("workflow"), "params": a.get("params") or {}},
                                      pid=a["project"], cid=a["character"])(s))),
    Op("character_reference", ("motion", "set-reference"), "Set the reference picture of a character from a file.", [P_PROJECT, P_CHAR, Param("image", "path", required=True)], lambda s, a: s.set_character_reference(a["project"], a["character"], Path(_file(a["image"])))),
    Op("character_candidate_review", ("motion", "review-candidate"), "Approve or reject a reference candidate.", [P_PROJECT, P_CHAR, Param("candidate", required=True), Param("decision", required=True, choices=("approved", "rejected")), Param("note", default="")],
       lambda s, a: s.ws.review_candidate(a["project"], a["character"], a["candidate"], a["decision"], a.get("note") or ""), perm="review"),
    Op("character_master", ("motion", "replace-master"), "Replace a locked reference with an approved candidate.", [P_PROJECT, P_CHAR, Param("direction", required=True), Param("candidate", required=True), Param("reason", required=True)],
       lambda s, a: s.ws.replace_master(a["project"], a["character"], a["direction"], a["candidate"], a["reason"]), perm="review"),
    Op("character_report", ("motion", "report"), "Consistency report over the animations of a character.", [P_PROJECT, P_CHAR, Param("animations", "list")],
       lambda s, a: s.character_report(a["project"], a["character"], a.get("animations") or ["idle", "walk", "attack"])),
    Op("generate_animation", ("motion", "generate-raw"), "Low-level generation with a prompt template / workflow (template, direction, layout …).", [P_PROJECT, Param("values", "json", required=True, help='{"character_id","template","direction","workflow_id","params","layout","note"}'), P_PROVIDER],
       lambda s, a: _job_brief(_route("api_generate", {**a["values"], "provider_id": a.get("provider") or a["values"].get("provider_id") or "auto"}, pid=a["project"])(s))),
    Op("generate_batch", ("motion", "generate-batch"), "Several low-level generations with one budget.", [P_PROJECT, Param("items", "json", required=True), Param("budget", "int", required=True)],
       lambda s, a: _job_brief(_route("api_batch", {"items": a["items"], "budget": a["budget"]}, pid=a["project"])(s))),
    Op("prompt_preview", ("motion", "prompt"), "The prompt a generation would send.", [P_PROJECT, P_CHAR, Param("values", "json")],
       lambda s, a: _route("api_prompt_preview", {**(a.get("values") or {}), "project_id": a["project"], "character_id": a["character"]})(s)),

    # ---------------------------------------------------------------- jobs and queue
    Op("job_retry", ("studio", "retry-job"), "Run a failed or cancelled job again.", [P_JOB], lambda s, a: _job_brief(s.jobs.retry(a["job"]))),
    Op("job_rerun", ("studio", "rerun-job"), "Run a finished job again with changed parameters.", [P_JOB, Param("params", "json"), Param("budget", "int")], lambda s, a: _job_brief(s.jobs.rerun(a["job"], *_rerun_params(a)))),
    Op("job_edit", ("studio", "edit-job"), "Change a waiting job before it starts.", [P_JOB, Param("params", "json"), Param("budget", "int")], lambda s, a: _job_brief(s.jobs.edit(a["job"], *_rerun_params(a)))),
    Op("job_first", ("studio", "job-first"), "Move a waiting job to the front.", [P_JOB], lambda s, a: _job_brief(s.jobs.prioritize(a["job"]))),
    Op("job_details", ("studio", "job-details"), "A job with the prompts, parameters and errors of every call.", [P_JOB], lambda s, a: s.jobs.get(a["job"])),
    Op("job_release", ("studio", "release-job"), "Let a held job start (the person asked to be asked).", [P_JOB], lambda s, a: _job_brief(s.jobs.release(a["job"])), perm="settings"),
    Op("queue_control", ("studio", "queue"), "Pause the queue, or clear finished jobs.", [Param("do", required=True, choices=("pause", "clear")), Param("days", "int", help="clear: older than N days")],
       lambda s, a: s.jobs.clear(float(a.get("days") or 0)) if a["do"] == "clear" else s.jobs.pause(True)),
    Op("queue_resume", ("studio", "resume-queue"), "Let a paused queue go on.", [], lambda s, a: s.jobs.pause(False), perm="settings"),

    # ---------------------------------------------------------------- AI flow, settings, connections
    Op("flow_set", ("studio", "set-flow"), "Change AI flow: routes, hold, daily_limit, provider_limits, defaults, rules.", [Param("values", "json", required=True)],
       lambda s, a: (s.flow.update({k: v for k, v in a["values"].items() if k != "agent"}), s.flow.overview())[1], perm="settings"),
    Op("flow_profile", ("studio", "flow-profile"), "Save a generator profile (name, provider_id, workflow_id, params), or delete one.", [Param("values", "json"), Param("delete", help="profile id")],
       lambda s, a: s.flow.delete_profile(a["delete"]) if a.get("delete") else s.flow.save_profile(a.get("values") or {}), perm="settings"),
    Op("settings_get", ("studio", "settings"), "Studio settings with their current values.", [], lambda s, a: __import__("artstudio.settings", fromlist=["describe"]).describe(s)),
    Op("settings_set", ("studio", "set"), "Change studio settings, {key: value}. Programs, folders and download servers stay with the person.", [Param("values", "json", required=True)], _settings_set, perm="settings"),
    Op("connection_list", ("studio", "connections"), "Connected APIs and local servers (keys are never shown) and the types that can be added.", [],
       lambda s, a: (lambda c: {"types": c.describe_types(), "connections": [c.public(x) for x in c.load(s.cfg)]})(__import__("artstudio.connections", fromlist=["load"]))),
    Op("connection_save", ("studio", "connect"), "Add or change a connection (without its key; the person types that in the studio).", [Param("connection", "json", required=True)], _connection_save, perm="settings"),
    Op("connection_delete", ("studio", "disconnect"), "Remove a connection.", [Param("id", required=True)], lambda s, a: __import__("artstudio.connections", fromlist=["delete"]).delete(s, a["id"]), perm="settings"),
    Op("connection_test", ("studio", "test-connection"), "Reach a saved connection and list its models (no picture, no cost).", [Param("id", required=True)],
       lambda s, a: __import__("artstudio.connections", fromlist=["test"]).test(s, None, a["id"], None), perm="settings"),

    # ---------------------------------------------------------------- environments, workflows, packs
    Op("env_setup", ("studio", "setup"), "Prepare everything for local AI in one job: goals draw (ComfyUI + a fitting model) and / or 3d (TripoSR).", [Param("goals", "list", required=True, help="draw 3d"), Param("kit", choices=("light", "best"))],
       lambda s, a: _job_brief(s.easy_setup(a["goals"], a.get("kit"))), perm="install"),
    Op("env_install", ("studio", "install"), "Install or repair one environment.", [Param("component", required=True, choices=("comfyui", "triposr"))], lambda s, a: _job_brief(s.envs.install(a["component"])), perm="install"),
    Op("env_model", ("studio", "get-model"), "Download a model for ComfyUI: catalog id, or url + folder (.safetensors / .gguf).", [Param("catalog"), Param("url"), Param("folder")], _model, perm="install"),
    Op("env_start", ("studio", "start-comfyui"), "Start the local ComfyUI.", [Param("wait", "int", help="seconds (default 90)")], lambda s, a: s.envs.start(wait=min(300, a.get("wait") or 90)), perm="run"),
    Op("env_stop", ("studio", "stop-comfyui"), "Stop the ComfyUI the studio started.", [], lambda s, a: s.envs.stop(), perm="run"),
    Op("env_log", ("studio", "env-log"), "End of a log: comfyui, triposr, install-comfyui, install-triposr.", [Param("name", required=True), Param("lines", "int")], lambda s, a: s.envs.log_tail(a["name"], a.get("lines") or 80)),
    Op("workflow_list", ("studio", "workflows"), "ComfyUI workflow templates; id = one with its inputs.", [Param("id")], lambda s, a: s.registry.workflows.get(a["id"]) if a.get("id") else {"workflows": s.registry.workflows.list()}),
    Op("workflow_import", ("studio", "add-workflow"), "Add a ComfyUI workflow (API format JSON).", [Param("name", required=True), Param("category", required=True), Param("workflow", "json", required=True), Param("overrides", "json"), Param("description", default="")],
       lambda s, a: _route("api_wf_import", {k: a.get(k) for k in ("name", "category", "workflow", "overrides", "description")})(s)),
    Op("workflow_check", ("studio", "check-workflow"), "Can this workflow run on the ComfyUI server?", [Param("id", required=True), Param("params", "json")], lambda s, a: s.registry.get("comfyui").check_workflow(a["id"], a.get("params"))),
    Op("workflow_delete", ("studio", "drop-workflow"), "Delete an imported workflow.", [Param("id", required=True)], lambda s, a: (s.registry.workflows.delete(a["id"]), {"deleted": a["id"]})[1], perm="delete"),
    Op("pack_import", ("assets", "import-pack"), "Bring items of a mounted asset pack into a project (linked by default).", [P_PROJECT, Param("pack", required=True), Param("items", "list"), Param("tags", "list"), Param("query"), Param("copy", "bool")],
       lambda s, a: _job_brief(_route("api_pack_import", {k: a.get(k) for k in ("pack", "items", "tags", "query", "copy")}, pid=a["project"])(s))),
]


def _live(s, a):
    st = s.monitor.status()
    st.pop("history", None)
    out = {**st, "images": []}
    if a.get("picture"):
        import base64
        for j in st["running"]:
            p = s.monitor.preview(j["id"])
            if p:
                out["images"].append(f"data:{p[1]};base64,{base64.b64encode(p[0]).decode()}")
    if not out["images"]:
        out.pop("images")
    return out
