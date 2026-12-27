"""HTTP routes of the settings centre, connections, environments, AI flow, remix, library and prop turner.

These are UI routes (session cookie): everything that changes keys, settings, installs or deletes for good is therefore
a human action. Agents get the safe part through ``artstudio/ops.py``.
"""
from __future__ import annotations

from ..util import StudioError, safe_join
from .app import _save_upload, route

PID = r"(?P<pid>[a-z0-9_-]+)"
AID = r"(?P<aid>[a-z0-9_-]+)"


def _local(h, what: str) -> None:
    """Installing software and starting programs is only for the person at this computer."""
    if h.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        raise StudioError(f"{what} is only possible on the computer the studio runs on", code="local_only")


# ---------------------------------------------------------------- settings
@route("GET", r"/api/settings")
def api_settings(s, h, m, q, body):
    from ..settings import describe
    return describe(s)


@route("POST", r"/api/settings")
def api_settings_save(s, h, m, q, body):
    from ..settings import apply
    _local(h, "Changing settings")
    return apply(s, body.get("values") or {})


@route("POST", r"/api/settings/pick-folder")
def api_pick_folder(s, h, m, q, body):
    from ..config import pick_directory
    _local(h, "The folder picker")
    p = pick_directory(str(body.get("initial") or ""), title="Choose a folder")
    return {"path": p or "", "cancelled": not p}


# ---------------------------------------------------------------- connections
@route("GET", r"/api/connections")
def api_connections(s, h, m, q, body):
    from .. import connections, secrets
    return {"types": connections.describe_types(), "connections": [connections.public(c) for c in connections.load(s.cfg)],
            "secrets_file": str(secrets.secrets_path()), "hf_token": secrets.hint("hf_token")}


@route("POST", r"/api/connections")
def api_connection_save(s, h, m, q, body):
    from .. import connections
    _local(h, "Changing connections")
    key = body.get("key")
    return connections.save(s, body.get("connection") or {}, None if key is None else str(key))


@route("POST", r"/api/connections/test")
def api_connection_test(s, h, m, q, body):
    from .. import connections
    _local(h, "Testing connections")
    return connections.test(s, body.get("connection"), body.get("id"), body.get("key") or None)


@route("DELETE", r"/api/connections/(?P<cid>[a-z0-9_-]+)")
def api_connection_delete(s, h, m, q, body):
    from .. import connections
    _local(h, "Changing connections")
    return connections.delete(s, m["cid"])


@route("POST", r"/api/connections/hf-token")
def api_hf_token(s, h, m, q, body):
    from .. import secrets
    _local(h, "Changing keys")
    secrets.set_secret("hf_token", str(body.get("token") or ""))
    return {"hf_token": secrets.hint("hf_token")}


@route("GET", r"/api/providers/(?P<prov>[a-z0-9_-]+)/models")
def api_provider_models(s, h, m, q, body):
    p = s.registry.get(m["prov"])
    if not hasattr(p, "model_lists"):
        return {}
    return p.model_lists(refresh="refresh" in q)


# ---------------------------------------------------------------- environments
@route("GET", r"/api/envs")
def api_envs(s, h, m, q, body):
    return s.envs.status()


@route("GET", r"/api/envs/log/(?P<name>[a-z-]+)")
def api_env_log(s, h, m, q, body):
    return s.envs.log_tail(m["name"], int(q.get("lines", ["200"])[0]))


@route("POST", r"/api/envs/(?P<what>install|adopt|start|stop|model)")
def api_env_do(s, h, m, q, body):
    _local(h, "Managing local environments")
    w = m["what"]
    if w == "install":
        return s.envs.install(str(body.get("component")))
    if w == "adopt":
        return s.envs.adopt(str(body.get("dir") or ""))
    if w == "start":
        return s.envs.start(wait=float(body.get("wait") or 0))
    if w == "stop":
        return s.envs.stop()
    return s.envs.download_model(catalog=body.get("catalog"), url=body.get("url"), folder=body.get("folder"), filename=body.get("filename"),
                                 allow_pickle=bool(body.get("allow_pickle")))


# ---------------------------------------------------------------- AI flow
@route("GET", r"/api/flow")
def api_flow(s, h, m, q, body):
    return s.flow.overview()


@route("POST", r"/api/flow")
def api_flow_save(s, h, m, q, body):
    s.flow.update(body)
    return s.flow.overview()


@route("POST", r"/api/flow/profiles")
def api_profile_save(s, h, m, q, body):
    return s.flow.save_profile(body)


@route("DELETE", r"/api/flow/profiles/(?P<id>[a-z0-9_-]+)")
def api_profile_delete(s, h, m, q, body):
    return s.flow.delete_profile(m["id"])


@route("POST", r"/api/queue/(?P<do>pause|resume|clear)")
def api_queue(s, h, m, q, body):
    if m["do"] == "clear":
        return s.jobs.clear(float(body.get("days") or 0), tuple(body.get("statuses") or ("succeeded", "failed", "cancelled")))
    return s.jobs.pause(m["do"] == "pause")


@route("POST", r"/api/jobs/(?P<jid>[a-z0-9_-]+)/(?P<do>release|first|edit|rerun)")
def api_job_control(s, h, m, q, body):
    b = body.get("budget")
    b = None if b in (None, "") else int(b)
    return {"release": lambda: s.jobs.release(m["jid"]), "first": lambda: s.jobs.prioritize(m["jid"]),
            "edit": lambda: s.jobs.edit(m["jid"], body.get("patch") or {}, b), "rerun": lambda: s.jobs.rerun(m["jid"], body.get("patch") or {}, b)}[m["do"]]()


@route("GET", r"/api/jobs/(?P<jid>[a-z0-9_-]+)/trace/(?P<name>[0-9a-f-]+)\.png")
def api_trace(s, h, m, q, body):
    f = safe_join(s.flow.trace_dir(m["jid"]), m["name"] + ".png")
    if not f.is_file():
        raise StudioError("This picture is no longer stored", code="gone")
    return (f.read_bytes(), "image/png")


# ---------------------------------------------------------------- remix
@route("GET", r"/api/remix/ops")
def api_remix_ops(s, h, m, q, body):
    from ..remix import PRESET_GROUPS, describe_ops
    return {**describe_ops(), "presets": s.remix_presets(), "preset_groups": [{"id": k, "label": v[0], "label_zh": v[1]} for k, v in PRESET_GROUPS.items()]}


@route("POST", rf"/api/projects/{PID}/remix/preview")
def api_remix_preview(s, h, m, q, body):
    return s.remix_preview(m["pid"], body["asset"], body.get("chain") or [])


@route("POST", rf"/api/projects/{PID}/remix/variants")
def api_remix_variants(s, h, m, q, body):
    return s.remix_variants(m["pid"], body["asset"], body.get("presets"))


@route("POST", rf"/api/projects/{PID}/remix/save")
def api_remix_save(s, h, m, q, body):
    a = s.remix_save(m["pid"], body["asset"], body.get("chain") or [], body.get("name") or None, bool(body.get("replace")))
    return {"asset_id": a["id"], "name": a["name"]}


@route("POST", rf"/api/projects/{PID}/remix/batch")
def api_remix_batch(s, h, m, q, body):
    from ..remix import normalize_chain
    ids = body.get("assets") or []
    chains = [{"name": str(c.get("name") or "")[:60], "chain": normalize_chain(c.get("chain"))} for c in body.get("chains") or []]
    if not ids or not chains:
        raise StudioError("Choose at least one asset and one look", code="nothing_selected")
    if body.get("replace") and len(chains) > 1:
        raise StudioError("Replacing works with one look at a time", code="bad_remix")
    return s.jobs.submit("remix", {"asset_ids": ids, "chains": chains, "replace": bool(body.get("replace"))}, project_id=m["pid"],
                         label=f"remix {len(ids)} × {len(chains)}")


@route("POST", rf"/api/projects/{PID}/remix/ai")
def api_remix_ai(s, h, m, q, body):
    from ..remix import normalize_chain
    ids = body.get("assets") or []
    if not ids:
        raise StudioError("Select at least one asset", code="nothing_selected")
    if not str(body.get("prompt") or "").strip():
        raise StudioError("Write what should change", code="no_description")
    p = {"asset_ids": ids, "prompt": body["prompt"], "provider_id": body.get("provider_id") or "auto", "workflow_id": body.get("workflow_id"),
         "params": body.get("params") or {}, "strength": float(body.get("strength") or 0.5), "chain": normalize_chain(body.get("chain") or []),
         "name": body.get("name"), "keep_palette": bool(body.get("keep_palette"))}
    return s.jobs.submit("remix_ai", p, project_id=m["pid"], budget=int(body.get("budget") or len(ids)), label=f"AI redraw: {p['prompt'][:50]}")


@route("POST", r"/api/remix/presets")
def api_remix_preset(s, h, m, q, body):
    return s.save_remix_preset(body.get("name"), body.get("chain"))


@route("DELETE", r"/api/remix/presets/(?P<id>[a-z0-9_-]+)")
def api_remix_preset_del(s, h, m, q, body):
    return s.delete_remix_preset(m["id"])


@route("POST", r"/api/forge/variants")
def api_forge_variants(s, h, m, q, body):
    return s.forge_variants(body["builder"], body.get("params"), int(body.get("count") or 8), body.get("seed"), body.get("keep"))


@route("POST", rf"/api/projects/{PID}/prop3d")
def api_prop3d(s, h, m, q, body):
    p = {k: body[k] for k in ("asset", "mesh_from", "name", "views", "size", "pitch", "start", "colors", "resolution", "split") if body.get(k) not in (None, "")}
    if body.get("image"):
        p["image"] = str(_save_upload(s, body.get("filename") or "prop.png", body["image"]))
    if not any(k in p for k in ("asset", "image", "mesh_from")):
        raise StudioError("Choose an asset or a picture", code="bad_request")
    if not p.get("mesh_from") and s.envs.tripo_state()["state"] != "ready":
        raise StudioError("TripoSR is not installed yet (System & settings → Environments)", code="triposr_missing")
    return s.jobs.submit("prop3d", p, project_id=m["pid"], label=f"3D turnaround {p.get('name') or p.get('asset') or p.get('mesh_from') or ''}".strip())


# ---------------------------------------------------------------- library
@route("GET", rf"/api/projects/{PID}/library")
def api_library(s, h, m, q, body):
    return s.library.get(m["pid"])


@route("POST", rf"/api/projects/{PID}/library/batch")
def api_library_batch(s, h, m, q, body):
    return s.library.batch(m["pid"], body.get("action"), body.get("assets") or [], body.get("value"))


@route("POST", rf"/api/projects/{PID}/library/collections")
def api_collection(s, h, m, q, body):
    return s.library.save_collection(m["pid"], body.get("name"), body.get("id"), body.get("assets"))


@route("DELETE", rf"/api/projects/{PID}/library/collections/(?P<cid>[a-z0-9_-]+)")
def api_collection_del(s, h, m, q, body):
    return s.library.delete_collection(m["pid"], m["cid"])


@route("POST", rf"/api/projects/{PID}/library/searches")
def api_search_save(s, h, m, q, body):
    return s.library.save_search(m["pid"], str(body.get("name") or ""), body.get("filters"))


@route("GET", rf"/api/projects/{PID}/library/duplicates")
def api_duplicates(s, h, m, q, body):
    return s.library.duplicates(m["pid"])


@route("GET", r"/api/trash")
def api_trash(s, h, m, q, body):
    return s.library.trash_list(q.get("project", [None])[0])


@route("GET", r"/api/trash/thumb")
def api_trash_thumb(s, h, m, q, body):
    return (s.library.trash_thumb(q["key"][0]).read_bytes(), "image/png")


@route("POST", r"/api/trash/(?P<do>restore|purge)")
def api_trash_do(s, h, m, q, body):
    if m["do"] == "restore":
        return s.library.trash_restore(body.get("keys") or [])
    if body.get("confirm") is not True:
        raise StudioError("Deleting for good needs a confirmation", code="confirm_mismatch")
    return s.library.trash_purge(None if body.get("all") else body.get("keys") or [])


@route("GET", r"/api/storage")
def api_storage(s, h, m, q, body):
    return s.library.storage()


@route("POST", r"/api/storage/cleanup")
def api_cleanup(s, h, m, q, body):
    return s.library.cleanup(body.get("what") or [])


# ---------------------------------------------------------------- easy AI page
@route("GET", r"/api/easy")
def api_easy(s, h, m, q, body):
    return s.easy_status()


@route("POST", r"/api/easy/setup")
def api_easy_setup(s, h, m, q, body):
    _local(h, "Installing")
    return s.easy_setup(body.get("goals") or [], body.get("kit"))


@route("POST", r"/api/easy/fix")
def api_easy_fix(s, h, m, q, body):
    _local(h, "Changing local programs")
    return s.easy_fix(str(body.get("what") or ""))


@route("GET", r"/api/easy/words")
def api_easy_words(s, h, m, q, body):
    return s.easy_translate(q.get("text", [""])[0][:1500])


@route("GET", r"/api/easy/why/(?P<jid>[a-z0-9_-]+)")
def api_easy_why(s, h, m, q, body):
    from ..easy import explain
    j = s.jobs.get(m["jid"])
    return {**explain(j.get("error_code"), j.get("error") or "", j.get("error_details")), "error": j.get("error"), "code": j.get("error_code")}


@route("GET", rf"/api/projects/{PID}/easy")
def api_easy_list(s, h, m, q, body):
    return s.easy_list(m["pid"])


@route("POST", rf"/api/projects/{PID}/easy/draw")
def api_easy_draw(s, h, m, q, body):
    return s.easy_submit(m["pid"], body)


@route("POST", rf"/api/projects/{PID}/easy/upload")
def api_easy_upload(s, h, m, q, body):
    name = str(body.get("filename") or "picture.png")
    return {"picture": s.easy_upload(m["pid"], _save_upload(s, name, body["data"]), name.rsplit(".", 1)[0])}


@route("POST", rf"/api/projects/{PID}/easy/(?P<do>preview|keep|character|delete|check3d)")
def api_easy_do(s, h, m, q, body):
    pid, do = m["pid"], m["do"]
    if do == "delete":
        return s.easy_delete(pid, body.get("pictures") or [])
    if do == "check3d":
        return s.easy_check3d(pid, pic=body.get("picture"), asset=body.get("asset"))
    if do == "character":
        return s.easy_character(pid, body["picture"], body.get("name"))
    kw = {"cut": body.get("cut"), "size": int(body.get("size") or 0), "colors": int(32 if body.get("colors") is None else body["colors"]), "pixel": body.get("pixel")}
    if do == "preview":
        return s.easy_preview(pid, body["picture"], **kw)
    a = s.easy_keep(pid, body["picture"], body.get("name"), **kw)
    return {"asset_id": a["id"], "name": a["name"]}


@route("POST", rf"/api/projects/{PID}/easy/build3d")
def api_easy_build3d(s, h, m, q, body):
    from ..ops import call
    return s.jobs.get(call(s, "prop_3d", {"project": m["pid"], "asset": body.get("asset"), "picture": body.get("picture"), "resolution": body.get("resolution") or 192, "views": 8, "size": 64}, human=True)["job"]["id"])


@route("GET", rf"/api/projects/{PID}/easy/(?P<pic>[a-z0-9_-]+)\.png")
def api_easy_png(s, h, m, q, body):
    f = s.easy_picture(m["pid"], m["pic"])[1]
    if "w" in q:        # gallery size
        import io

        from PIL import Image
        with Image.open(f) as im:
            im = im.convert("RGBA")
            im.thumbnail((int(q["w"][0]),) * 2)
            b = io.BytesIO()
            im.save(b, "PNG")
        return (b.getvalue(), "image/png")
    return (f.read_bytes(), "image/png")


@route("GET", rf"/api/projects/{PID}/assets/{AID}/mesh\.glb")
def api_mesh_glb(s, h, m, q, body):
    from ..mesh3d import to_glb
    s.ws.get_asset(m["pid"], m["aid"])
    f = s.ws.asset_dir(m["pid"], m["aid"]) / "source" / "mesh.obj"
    if not f.is_file():
        raise StudioError("This asset has no stored mesh", code="bad_mesh")
    return (to_glb(f), "model/gltf-binary")


# ---------------------------------------------------------------- live view
@route("GET", r"/api/monitor")
def api_monitor(s, h, m, q, body):
    return s.monitor.status()


@route("GET", r"/api/monitor/preview/(?P<jid>[a-z0-9_-]+)")
def api_monitor_preview(s, h, m, q, body):
    p = s.monitor.preview(m["jid"])
    if not p:
        raise StudioError("No live picture right now", code="gone")
    return p


# ---------------------------------------------------------------- skill composer
@route("GET", r"/api/skills")
def api_skills(s, h, m, q, body):
    from ..skill import describe
    return describe()


@route("POST", r"/api/skills/compose")
def api_skill_compose(s, h, m, q, body):
    from ..skill import compose
    return compose(body.get("recipe"), body.get("a") or {}, body.get("b") or {}, body.get("options"), body.get("look_a") or None, body.get("look_b") or None)


@route("POST", rf"/api/projects/{PID}/skills/(?P<do>preview|save)")
def api_skill_do(s, h, m, q, body):
    if m["do"] == "preview":
        return s.skill_preview(m["pid"], body.get("spec"))
    a = s.skill_save(m["pid"], body.get("spec"), body.get("name"), body.get("replace") or None)
    return {"asset_id": a["id"], "name": a["name"]}


# ---------------------------------------------------------------- agent access
@route("GET", r"/api/access")
def api_agent_access(s, h, m, q, body):
    import sys

    from ..flow import AGENT_RIGHTS
    from ..mcp import ROOT, SERVER_NAME
    from ..mcp.server import CORE
    from ..ops import OPS, call
    on = s.flow.rights()
    py = sys.executable
    env = {"PYTHONPATH": str(ROOT)}
    jobs = [j for j in s.jobs.list(200) if j.get("by") == "agent"][:12]
    return {"rights": [{"id": k, "on": on[k], "default": v[0], "label": v[1], "label_zh": v[2], "tools": [o.name for o in OPS if o.perm == k]} for k, v in AGENT_RIGHTS.items()],
            "status": call(s, "mcp_status", {}, human=True), "name": SERVER_NAME, "command": py, "args": ["-m", "artstudio.mcp"], "env": env, "cwd": str(ROOT),
            "tools": [{"name": o.name, "group": o.cli[0], "what": o.summary, "perm": o.perm} for o in OPS if o.mcp], "core": len(CORE),
            "jobs": [{k: j.get(k) for k in ("id", "label", "status", "created_at", "project_id")} for j in jobs]}
