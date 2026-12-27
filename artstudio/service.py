"""Studio service layer shared by the HTTP API, the agent CLI and job handlers."""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from PIL import Image

from . import actions as action_plans
from . import adapters
from .animation import TEMPLATES, add_layer, create_animation_asset, edit_frames, frame_path, reprocess, replace_frame
from .config import Config, config_file_path, default_assets_local, find_ffmpeg, load_config, pick_directory, save_config_fields, using_config
from .easy import EasyMixin
from .export import contact_sheet, export_assets
from .jobs import JobQueue
from .processing import importers
from .processing.frames import (depixelate, estimate_pixel_scale, remove_background, slice_auto, slice_grid)
from .processing.sheet import SheetRejected, process_sheet, reference_palette
from .prop3d import Prop3DMixin
from .prompts import build_keyframe_prompt, build_master_prompt
from .providers import Registry
from .providers.base import GenerationError, GenerationRequest
from .qa import check_asset, check_animation_set, check_character_directions
from .remix_service import RemixMixin
from .skill import SkillMixin
from .tagging import builder_tags
from .util import StudioError, new_id, now, read_json, write_json
from .workspace import Workspace

log = logging.getLogger("artstudio.service")



def _builder_loop(b, params) -> bool:
    """Builder LOOP: a bool, or a function of the builder params (e.g. character_kit loops idle/walk/run only)."""
    v = getattr(b, "LOOP", False)
    return bool(v(**(params or {})) if callable(v) else v)

class Studio(RemixMixin, Prop3DMixin, SkillMixin, EasyMixin):
    def __init__(self, cfg: Config | None = None, workers: int = 2, enable_mock: bool = True,
                 config_path: str | os.PathLike | None = None):
        self.config_path = Path(config_path) if config_path else None
        self.cfg = cfg or load_config(config_path)
        self.ws = Workspace(self.cfg.workspace_path)
        self.registry = Registry(self.cfg, self.ws.root, enable_mock=enable_mock)
        self.ffmpeg = find_ffmpeg(self.cfg)
        from .envs import EnvService
        from .flow import FlowControl
        self.flow = FlowControl(self)
        self.envs = EnvService(self)
        from .library import Library
        from .monitor import Monitor
        self.monitor = Monitor(self)
        self.library = Library(self)
        self.jobs = JobQueue(self.ws, {
            "procedural": self._job_procedural,
            "import": self._job_import,
            "generate": self._job_generate,
            "regenerate_frame": self._job_regenerate,
            "export": self._job_export,
            "batch_generate": self._job_batch_generate,
            "replay_recipe": self._job_replay,
            "action_prompts": self._job_action_prompts,
            "batch_actions": self._job_batch_actions,
            "reference_candidates": self._job_reference_candidates,
            "import_pack": self._job_import_pack,
            "char3d_run": self._job_char3d_run,
            "materialize_links": self._job_materialize_links,
            "remix": self._job_remix,
            "remix_ai": self._job_remix_ai,
            "prop3d": self._job_prop3d,
            "easy_draw": self._job_easy_draw,
            "env_easy_setup": self._job_easy_setup,
            "env_install": lambda p, ctx, budget, job: self.envs.job_install(p, ctx),
            "env_model": lambda p, ctx, budget, job: self.envs.job_model(p, ctx),
        }, workers=workers, hold=self.flow.should_hold,
            on_delete=lambda jid: shutil.rmtree(self.flow.trace_dir(jid), ignore_errors=True))
        self._char3d = None
        self.server_info = None   # set by the web server (url, port, pid) for studio_open_ui
        self.ws.link_mounted = self._link_mounted
        self.ws.link_materialize = self._materialize_link
        self.ws.link_materialize_async = self._materialize_links_async
        self.ws.source_mounted = self._source_mounted

    def reload_providers(self) -> None:
        """Apply changed settings / connections to the running studio."""
        self.registry.reload()
        self.ffmpeg = find_ffmpeg(self.cfg)

    def _generator(self, stage: str, provider_id: str | None, workflow_id: str | None, params: dict | None):
        """Resolve "auto" / profile ids and check availability → (provider, provider id, workflow id, params)."""
        pid_, wf, params = self.flow.resolve(stage, provider_id, workflow_id, params)
        prov = self.registry.get(pid_)
        st = prov.status()
        if not st.available:
            raise GenerationError(f"Provider '{pid_}' unavailable: {st.reason}", "provider_unavailable")
        return prov, pid_, wf, params

    @property
    def char3d(self):
        """3D character pipeline (artstudio.char3d.Char3DService)."""
        if self._char3d is None:
            from .char3d import Char3DService
            self._char3d = Char3DService(self)
        return self._char3d

    # ------------------------------------------------------------------ Pixel Forge
    def procedural(self, pid: str, builder: str, params: dict | None = None, name: str | None = None,
                   character_id: str | None = None, ctx=None, edits: dict | None = None) -> dict:
        from .procedural import BUILDERS
        from .providers.base import JobContext
        b = BUILDERS.get(builder)
        if not b:
            raise StudioError(f"Unknown builder {builder}. Available: {sorted(BUILDERS)}")
        prov = self.registry.get("procedural")
        tmp = self.ws.root / "tmp" / new_id("atl")
        req = GenerationRequest("procedural", {"home": str(self.ws.engine_home(pid)), "builder": builder,
                                               "builder_params": params or {}, "edits": edits or None}, out_dir=tmp)
        with using_config(self.cfg):
            res = prov.generate(req, ctx or JobContext())
        frames = [(Image.open(p).convert("RGBA"), d) for p, d in zip(res.images, res.metadata["durations"])]
        piv = list(b.pivot(**(params or {}))) if hasattr(b, "pivot") else [frames[0][0].width // 2, frames[0][0].height - 1]
        bleed = getattr(b, "FULL_BLEED", False)
        bleed = bool(bleed(**(params or {})) if callable(bleed) else bleed)
        asset = create_animation_asset(
            self.ws, pid, name or builder.replace("_", " ").title(), frames, anim_name=builder, mode="pixel",
            params={"mode": "pixel", "anchor": "source", "padding": 0, "canvas": list(frames[0][0].size),
                    "pivot": piv, **({"source_pivot": piv} if (hasattr(b, "pivot") or bleed) else {})},
            provider={"id": "procedural", "kind": "procedural", "is_test_fixture": False,
                      "details": {"calls": res.metadata["calls"]}},
            character_id=character_id, origin="procedural", asset_type=b.ASSET_TYPE if b.ASSET_TYPE != "animation" else "animation",
            loop=(edits or {}).get("loop") if (edits or {}).get("loop") is not None else _builder_loop(b, params),
            tags=builder_tags(builder, params))
        d = self.ws.asset_dir(pid, asset["id"])
        rec_dst = d / "source" / "doc.recipe"
        shutil.copyfile(res.metadata["recipe"], rec_dst)
        asset["procedural"] = {"engine": "artstudio-pixel", "doc_id": res.metadata["doc_id"], "recipe": "source/doc.recipe",
                               "builder": builder, "params": params or {}, "edits": edits or {}}
        asset["source_files"].append({"path": "source/doc.recipe", "role": "engine-recipe", "origin": "procedural"})
        if bleed:   # tile-aligned ground effects and slot/badge icons fill the canvas on purpose
            asset["animation"]["full_bleed"] = True
        shutil.rmtree(tmp, ignore_errors=True)
        self.ws.save_asset(asset)
        check_asset(self.ws, asset)
        return self.ws.get_asset(pid, asset["id"])

    def forge_preview(self, builder: str, params: dict | None = None, edits: dict | None = None) -> dict:
        """Pixel Forge live preview: build + edits in a throw-away engine home; frames as PNG data URLs."""
        import base64
        import io
        import time
        from .procedural import BUILDERS, cached_build
        from .procedural.edits import base_palette, final_palette, normalize
        from .providers.base import JobContext
        b = BUILDERS.get(builder)
        if not b:
            raise StudioError(f"Unknown builder {builder}. Available: {sorted(BUILDERS)}")
        t0 = time.time()
        tmp = self.ws.root / "tmp" / new_id("forge")
        try:
            with using_config(self.cfg):
                res = self.registry.get("procedural").generate(GenerationRequest(
                    "procedural", {"home": str(tmp / "home"), "builder": builder, "builder_params": params or {}, "edits": edits or None},
                    out_dir=tmp / "out"), JobContext())
                calls = cached_build(builder, params or {})
            frames = []
            for p in res.images:
                buf = io.BytesIO()
                with Image.open(p) as im:
                    size = im.size
                    im.save(buf, "PNG")
                frames.append("data:image/png;base64," + base64.b64encode(buf.getvalue()).decode())
            e = normalize(edits)
            return {"frames": frames, "durations": res.metadata["durations"], "size": list(size),
                    "base_palette": base_palette(calls), "palette": final_palette(calls, e),
                    "loop": e["loop"] if e["loop"] is not None else _builder_loop(b, params),
                    "ms": int((time.time() - t0) * 1000)}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def forge_thumbnail(self, builder: str) -> Path:
        """Cached first frame of a builder with default params (gallery thumbnails)."""
        from .procedural import BUILDERS
        if builder not in BUILDERS:
            raise StudioError(f"Unknown builder {builder}")
        mod = Path(BUILDERS[builder].__file__)
        out = self.ws.root / "cache" / "forge" / f"{builder}-{int(mod.stat().st_mtime)}.png"
        if not out.is_file():
            from .providers.base import JobContext
            tmp = self.ws.root / "tmp" / new_id("thumb")
            try:
                with using_config(self.cfg):
                    res = self.registry.get("procedural").generate(GenerationRequest(
                        "procedural", {"home": str(tmp / "home"), "builder": builder, "builder_params": {}}, out_dir=tmp / "out"), JobContext())
                pick = res.images[min(len(res.images) - 1, len(res.images) // 2)]
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(pick, out)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return out

    def draw_calls(self, pid: str, calls: list[dict], name: str, asset_type: str = "item", ctx=None) -> dict:
        """Run an agent-authored list of pixel-engine tool calls ({"name","arguments"}, "$DOC" = new doc id).
        Lets any item/effect/icon/tile be drawn without writing a builder."""
        from .providers.base import JobContext
        if not calls or calls[0].get("name") != "doc_new":
            raise StudioError("The first call must be doc_new")
        prov = self.registry.get("procedural")
        tmp = self.ws.root / "tmp" / new_id("drw")
        res = prov.generate(GenerationRequest("procedural", {"home": str(self.ws.engine_home(pid)), "calls": calls}, out_dir=tmp), ctx or JobContext())
        frames = [(Image.open(p).convert("RGBA"), d) for p, d in zip(res.images, res.metadata["durations"])]
        w, h = frames[0][0].size
        a = create_animation_asset(self.ws, pid, name, frames, anim_name="drawn", mode="pixel",
                                   params={"mode": "pixel", "anchor": "source", "padding": 0, "canvas": [w, h], "pivot": [w // 2, h - 1]},
                                   provider={"id": "procedural", "kind": "procedural", "is_test_fixture": False},
                                   origin="procedural", asset_type=asset_type, tags=["procedural", "agent-drawn"])
        d = self.ws.asset_dir(pid, a["id"])
        shutil.copyfile(res.metadata["recipe"], d / "source" / "doc.recipe")
        a["procedural"] = {"engine": "artstudio-pixel", "doc_id": res.metadata["doc_id"], "recipe": "source/doc.recipe", "builder": "agent-calls", "params": {}}
        shutil.rmtree(tmp, ignore_errors=True)
        self.ws.save_asset(a)
        check_asset(self.ws, a)
        return self.ws.get_asset(pid, a["id"])

    def replay_recipe(self, pid: str, recipe: Path, name: str, ctx=None) -> dict:
        from .providers.base import JobContext
        prov = self.registry.get("procedural")
        tmp = self.ws.root / "tmp" / new_id("rpl")
        res = prov.generate(GenerationRequest("procedural", {"home": str(self.ws.engine_home(pid)), "recipe": str(recipe)}, out_dir=tmp), ctx or JobContext())
        frames = [(Image.open(p).convert("RGBA"), d) for p, d in zip(res.images, res.metadata["durations"])]
        w, h = frames[0][0].size
        # art that reaches the canvas edge (grid effects, UI, framed icons) is placed 1:1, never shifted or grown
        edge = any((bb := im.getbbox()) and (bb[0] == 0 or bb[1] == 0 or bb[2] == w or bb[3] == h) for im, _ in frames)
        a = create_animation_asset(self.ws, pid, name, frames, anim_name="replay", mode="pixel",
                                   params={"mode": "pixel", "anchor": "source", "padding": 0, "canvas": [w, h], "pivot": [w // 2, h - 1],
                                           **({"source_pivot": [w // 2, h - 1]} if edge else {})},
                                   provider={"id": "procedural", "kind": "procedural", "is_test_fixture": False},
                                   origin="procedural", asset_type="effect", tags=["procedural", "replay"])
        d = self.ws.asset_dir(pid, a["id"])
        shutil.copyfile(recipe, d / "source" / "doc.recipe")
        a["procedural"] = {"engine": "artstudio-pixel", "doc_id": res.metadata["doc_id"], "recipe": "source/doc.recipe", "builder": "replay", "params": {}}
        shutil.rmtree(tmp, ignore_errors=True)
        return self.ws.save_asset(a)

    # ---- redo + versions: change a Forge asset's recipe, keep the old result as a version
    REDO_KEYS = ("params", "edits", "calls", "replace")

    @staticmethod
    def _merge_recipe(base: dict | None, patch: dict | None, replace: bool) -> dict:
        if replace:
            return dict(patch or {})
        out = dict(base or {})
        for k, v in (patch or {}).items():
            if v is None:
                out.pop(k, None)        # null removes a parameter (back to the builder default)
            else:
                out[k] = v
        return out

    def forge_redo(self, pid: str, aid: str, patch: dict | None = None, *, name: str | None = None, note: str = "",
                   ctx=None) -> dict:
        """Pixel Forge redo: rebuild an owned procedural asset with a patched recipe, IN PLACE (same asset id).
        patch = {"params": {...}, "edits": {...}} merges into the stored builder params / quick edits (null removes a
        key; "replace": true replaces them); assets drawn from an agent call list take {"calls": [...]} (the full new
        list). The previous result is kept as a full version ("before redo") and can be restored."""
        from .procedural import BUILDERS
        a = self.ws.get_asset(pid, aid)
        self.ws.require_owned(a)
        proc = a.get("procedural") or {}
        if not proc:
            raise StudioError(f"{aid} is not a Pixel Forge asset", code="not_procedural")
        patch = dict(patch or {})
        unknown = set(patch) - set(self.REDO_KEYS)
        if unknown:
            raise StudioError(f"Unknown redo keys {sorted(unknown)}; use {list(self.REDO_KEYS)}", code="bad_request")
        builder = proc.get("builder")
        old = {"builder": builder, "params": proc.get("params") or {}, "edits": proc.get("edits") or {}}
        replace = bool(patch.get("replace"))
        if builder in BUILDERS:
            if patch.get("calls"):
                raise StudioError("calls only apply to assets drawn from a call list (forge_draw)", code="bad_request")
            params = self._merge_recipe(old["params"], patch.get("params"), replace)
            edits = self._merge_recipe(old["edits"], patch.get("edits"), replace)
            if params == old["params"] and edits == old["edits"]:
                raise StudioError("The patch changes nothing (same params and edits)", code="no_change")
            new = self.procedural(pid, builder, params, name=a["name"], character_id=a.get("character_id"), ctx=ctx,
                                  edits=edits or None)
        elif builder == "agent-calls":
            if not patch.get("calls"):
                raise StudioError("This asset was drawn from an agent call list: pass patch.calls (the whole new list)",
                                  code="calls_required")
            new = self.draw_calls(pid, patch["calls"], a["name"], a["type"], ctx=ctx)
        else:
            raise StudioError(f"'{builder}' assets have no recipe parameters to change; draw a new one instead",
                              code="not_redoable")
        try:
            return self._adopt_redo(a, new, old, patch, name, note)
        finally:
            shutil.rmtree(self.ws.asset_dir(pid, new["id"]), ignore_errors=True)

    def _adopt_redo(self, a: dict, new: dict, old_recipe: dict, patch: dict, name: str | None, note: str) -> dict:
        """Move the freshly built asset's files into `a` (same id) after keeping a's current state as a version."""
        from .workspace import _LOCK
        pid, aid = a["project_id"], a["id"]
        d, nd = self.ws.asset_dir(pid, aid), self.ws.asset_dir(pid, new["id"])
        with _LOCK:
            cur = self.ws.get_asset(pid, aid)
            ver = self.ws.snapshot_asset(cur, "before redo" + (f": {note}" if note else ""), full=True,
                                         extra={"recipe": old_recipe})
            dropped = [f["id"] for f in (cur.get("animation") or {}).get("frames", []) if f.get("patch")]
            for sub in ("frames", "frames_src", "frames_base", "patches", "source"):
                shutil.rmtree(d / sub, ignore_errors=True)
                if (nd / sub).is_dir():
                    shutil.move(str(nd / sub), str(d / sub))
            for sub in ("frames", "source"):
                (d / sub).mkdir(exist_ok=True)
            old_auto = set(builder_tags(old_recipe["builder"], old_recipe["params"])) if old_recipe["builder"] else set()
            user_tags = [t for t in cur.get("tags", []) if t not in old_auto]
            m = dict(new)
            for k in ("id", "project_id", "character_id", "versions", "created_at", "exports", "derived_from"):
                if k in cur:
                    m[k] = cur[k]
            m["name"] = name or cur["name"]
            m["tags"] = list(dict.fromkeys(list(new.get("tags", [])) + user_tags))
            m["status"] = "candidate"
            m["qa"] = dict(new["qa"], manual={"decision": "pending", "note": "", "at": None})
            if cur.get("review"):
                m["review"] = dict(cur["review"], round=int(cur["review"].get("round", 1)) + 1,
                                   last_rework=(cur.get("qa") or {}).get("manual"))
            m["redo"] = {"at": now(), "from_version": ver["version"], "patch": patch, "note": note,
                         "dropped_pixel_patches": dropped}
            self.ws.save_asset(m)
        check_asset(self.ws, m)
        out = self.ws.get_asset(pid, aid)
        out["_redo"] = {"kept_as_version": ver["version"], "dropped_pixel_patches": len(dropped)}
        return out

    def asset_versions(self, pid: str, aid: str) -> dict:
        a = self.ws.get_asset(pid, aid)
        return {"asset_id": aid, "current": {"procedural": a.get("procedural"), "redo": a.get("redo"),
                                             "updated_at": a["updated_at"]},
                "versions": list(reversed(a.get("versions", [])))}

    # ---- accept reviews for generated assets ("accept" gate: a person accepts or reworks; rework notes feed redo)
    def request_review(self, pid: str, aids: list[str], note: str = "", by: str = "agent") -> dict:
        out = []
        for aid in aids:
            a = self.ws.get_asset(pid, aid)
            self.ws.require_owned(a)
            a["review"] = {"requested_at": now(), "by": by, "note": str(note or "")[:2000],
                           "round": int((a.get("review") or {}).get("round", 0)) + 1}
            a["qa"]["manual"] = {"decision": "pending", "note": "", "at": None}
            a["status"] = "candidate"
            self.ws.save_asset(a)
            out.append(aid)
        return {"submitted": out, "project_id": pid}

    def asset_review_queue(self, pid: str | None = None, status: str = "awaiting_review") -> list[dict]:
        want = {"awaiting_review": ("pending",), "rejected": ("rejected",), "all": ("pending", "rejected")}[status]
        out = []
        for p_ in ([pid] if pid else [x["id"] for x in self.ws.list_projects()]):
            for a in self.ws.list_assets(p_):
                r = a.get("review")
                dec = ((a.get("qa") or {}).get("manual") or {})
                if not r or a.get("ownership") == "linked" or dec.get("decision") not in want:
                    continue
                item = {"kind": "asset", "gate": "accept", "project_id": p_, "asset_id": a["id"], "name": a["name"],
                        "type": a["type"], "status": "rejected" if dec.get("decision") == "rejected" else "awaiting_review",
                        "since": dec.get("at") or r.get("requested_at"), "round": r.get("round", 1), "request_note": r.get("note"),
                        "procedural": bool(a.get("procedural")),
                        "thumb": next((f["file"] for f in (a.get("animation") or {}).get("frames", [])
                                       if f.get("status") != "rejected"), None)}
                if dec.get("decision") == "rejected":
                    item["review"] = {"note": dec.get("note", ""), "at": dec.get("at")}
                    item["suggested_next"] = "forge_redo" if a.get("procedural") else "regenerate"
                out.append(item)
        return sorted(out, key=lambda x: x["since"] or 0)

    def review_queue(self, pid: str | None = None, status: str = "awaiting_review") -> list[dict]:
        """Everything waiting for a person (awaiting_review) or for the agent (rejected): 3D gates + asset accepts."""
        gates = [dict(x, kind="char3d") for x in self.char3d.review_queue(pid, status)]
        return sorted(gates + self.asset_review_queue(pid, status), key=lambda x: x.get("since") or 0)

    def wait_for_review(self, pid: str | None = None, character: str | None = None, gate: str | None = None,
                        assets: list[str] | None = None, timeout: float = 300, poll: float = 1.0) -> dict:
        """Block until a person decides one of the targets (or anything currently awaiting review)."""
        import time

        def key(x):
            return (x["kind"], x["project_id"], x.get("character_id") or x.get("asset_id"), x["gate"])
        if character and not pid:
            raise StudioError("character needs project", code="bad_request")
        if gate and not character:
            raise StudioError("gate needs character", code="bad_request")
        waiting = self.review_queue(pid, "awaiting_review")
        if character:
            waiting = [x for x in waiting if x["kind"] == "char3d" and x["character_id"] == character
                       and (not gate or x["gate"] == gate)]
        if assets:
            waiting = [x for x in waiting if x["kind"] == "asset" and x["asset_id"] in assets]
        if not waiting:
            return {"decided": [], "still_waiting": [], "note": "nothing matching is awaiting review"}
        targets = {key(x): x for x in waiting}
        end = time.time() + max(0.0, min(float(timeout), 3600.0))
        while True:
            now_waiting = {key(x) for x in self.review_queue(pid, "awaiting_review")}
            done = [k for k in targets if k not in now_waiting]
            if done or time.time() >= end:
                decided = []
                for k in done:
                    x = targets[k]
                    if x["kind"] == "char3d":
                        g = self.char3d.review_get(x["project_id"], x["character_id"], x["gate"])
                        decided.append({**x, "status": g["status"], "review": (g["reviews"] or [None])[-1]})
                    else:
                        try:
                            a = self.ws.get_asset(x["project_id"], x["asset_id"])
                        except StudioError:
                            decided.append({**x, "status": "deleted"})
                            continue
                        m = a["qa"]["manual"]
                        decided.append({**x, "status": {"approved": "approved", "rejected": "rejected"}.get(m["decision"], a["status"]),
                                        "review": {"note": m.get("note", ""), "at": m.get("at")}})
                return {"decided": decided, "still_waiting": [targets[k] for k in targets if k not in done],
                        "timed_out": not done}
            time.sleep(poll)

    # ------------------------------------------------------------------ Asset Import
    def import_file(self, pid: str, path: Path, *, name: str | None = None, mode: str = "pixel", slicing: dict | None = None,
                    background: dict | None = None, normalize: dict | None = None, video: dict | None = None,
                    anim_name: str = "imported", direction: str = "none", character_id: str | None = None,
                    template: str | None = None, depixelate_block: int | str | None = None, fps: float | None = None,
                    provider: dict | None = None, origin: str = "imported", extra_files: list[Path] | None = None) -> dict:
        """Import PNG / sheet / PNG sequence / GIF / APNG / video and build a normalized animation asset."""
        path = Path(path)
        if not path.is_file():
            raise StudioError(f"File not found: {path}")
        kind = importers.sniff(path)
        rects = None
        steps = {"kind": kind}
        if extra_files:
            frames = importers.load_sequence([path] + [Path(p) for p in extra_files])
            steps["kind"] = "sequence"
        elif kind == "video":
            v = video or {}
            frames = importers.extract_video(path, self.ffmpeg, fps=float(v.get("fps", fps or 12)), max_frames=int(v.get("max_frames", 120)),
                                             start_s=float(v.get("start_s", 0)), duration_s=v.get("duration_s"), scale_width=v.get("scale_width"))
        elif kind == "animation":
            frames = importers.extract_animation(path)
        else:
            with Image.open(path) as im:
                sheet = im.convert("RGBA")
            if background and background.get("method", "auto") != "none":
                sheet, info = remove_background(sheet, mode=mode, method=background.get("method", "auto"), color=background.get("color"),
                                                tolerance=float(background.get("tolerance", 28)), connected=background.get("connected", True))
                steps["background"] = info
                background = None
            s = slicing or {"method": "single"}
            if s.get("method") == "grid":
                parts = slice_grid(sheet, int(s["cols"]), int(s["rows"]), s.get("count"), int(s.get("margin", 0)), int(s.get("spacing", 0)),
                                   tuple(s["cell"]) if s.get("cell") else None)
            elif s.get("method") == "auto":
                parts = slice_auto(sheet, int(s.get("merge_px", 4)), int(s.get("min_area", 16)))
            else:
                parts = [(sheet, [0, 0, sheet.width, sheet.height])]
            frames = [(p, int(s.get("duration_ms", 100))) for p, _ in parts]
            rects = [r for _, r in parts]
            steps["slicing"] = {**s, "frames": len(frames)}
        if fps and kind != "video":
            frames = [(im, round(1000 / fps)) for im, _ in frames]
        if background and background.get("method", "auto") != "none":
            out, infos = [], []
            for im, d in frames:
                im2, info = remove_background(im, mode=mode, method=background.get("method", "auto"), color=background.get("color"),
                                              tolerance=float(background.get("tolerance", 28)), connected=background.get("connected", True))
                out.append((im2, d)); infos.append(info)
            frames = out
            steps["background"] = infos[0] if infos else None
        if depixelate_block:
            blk = estimate_pixel_scale(frames[0][0]) if depixelate_block == "auto" else int(depixelate_block)
            frames = [(depixelate(im, blk), d) for im, d in frames]
            steps["depixelate_block"] = blk
        params = {"mode": mode, "anchor": "source", "padding": 4, **(normalize or {})}
        return create_animation_asset(self.ws, pid, name or path.stem, frames, anim_name=anim_name, direction=direction, mode=mode,
                                      params=params, provider=provider or {"id": "external", "kind": "import", "is_test_fixture": False},
                                      character_id=character_id, template=template, source_file=path, source_rects=rects,
                                      origin=origin, processing_note={"import": steps})

    # ------------------------------------------------------------------ Asset sources (mounted third-party art)
    def _source_mounted(self, source_id: str) -> bool:
        """Mounted check used for every linked asset / character in a listing: one folder scan per 2 s per location."""
        import time
        from .assets import sources as src
        key = (str(self.cfg.assets_local_path), os.environ.get("ARTSTUDIO_PACKS_DIR", ""),
               os.environ.get("ARTSTUDIO_ASSETS_LOCAL", ""), os.environ.get("ARTSTUDIO_CHARKIT_DIR", ""))
        c = getattr(self, "_mount_cache", None)
        if not c or c[0] != key or time.time() - c[1] > 2:
            c = (key, time.time(), {s.id for s in src.sources(self.cfg)})
            self._mount_cache = c
        return source_id in c[2]

    def _link_mounted(self, link: dict) -> bool:
        return self._source_mounted(link["source_id"])

    def _pack_asset(self, pid: str, s, it: dict, opts: dict, cid: str | None, aid: str | None = None) -> dict:
        """Create the asset for one source item (owned copy, or the cache of a linked asset when aid is a link)."""
        from .assets import sources as src
        from .util import slug
        d = src.load(s, it, opts)
        piv = list(d["pivot"])
        params = {"mode": "pixel", "anchor": "source", "padding": 0, "canvas": list(d["canvas"]), "pivot": piv,
                  "source_pivot": piv, "binary_alpha": bool(d.get("binary_alpha", False))}
        a = create_animation_asset(
            self.ws, pid, it["name"], d["frames"], anim_name=d.get("anim_name") or slug(it["id"].split("/")[-1]),
            direction=d.get("direction", "none"), mode="pixel", params=params,
            provider={"id": "pack", "kind": "import", "is_test_fixture": False,
                      "details": {"pack": s.id, "item": it["id"], "license": s.license}},
            character_id=cid, source_file=None if aid else d.get("source_file"), source_rects=d.get("source_rects"),
            origin="imported", asset_type=it["type"], loop=bool(d.get("loop")), events=[], tags=it["tags"],
            processing_note={"import": {"kind": "pack", "pack": s.id, "pack_item": it["id"], "options": opts}}, aid=aid)
        anim = a["animation"]
        anim["loop"]["hold_last"] = bool(d.get("hold_last", False))
        anim["loop"]["ping_pong"] = bool(d.get("ping_pong", False))
        if d.get("full_bleed"):
            anim["full_bleed"] = True
        anim["soft_alpha"] = not params["binary_alpha"]      # glows / shadows kept as drawn
        anim["blank_frames_ok"] = True                       # pauses are part of the pack's timing
        anim["source_cells"] = True                          # cells kept exactly as the pack cut them
        for k, v in (d.get("extra") or {}).items():
            a[k] = v
        if aid:
            a["ownership"] = "linked"
        a = self.ws.save_asset(a)
        check_asset(self.ws, a)
        return a

    def _materialize_link(self, link: dict) -> None:
        """Rebuild the frame cache of a linked asset from its (mounted) source item."""
        from .assets import sources as src
        s = src.get(link["source_id"], self.cfg, require_mounted=True)
        opts = src.options(s, link.get("options"))
        it = src.find_item(s, link["item_id"], opts)
        cache = self.ws.linked_cache_dir(link["project_id"], link["id"])
        shutil.rmtree(cache, ignore_errors=True)
        self._pack_asset(link["project_id"], s, it, opts, link.get("character_id"), aid=link["id"])

    def _materialize_links_async(self, pid: str) -> None:
        """Queue one background job per project that rebuilds missing linked-asset caches."""
        import threading
        lock = self.__dict__.setdefault("_mat_lock", threading.Lock())
        with lock:
            pending = self.__dict__.setdefault("_mat_pending", set())
            if pid in pending:
                return
            pending.add(pid)
        self.jobs.submit("materialize_links", {}, project_id=pid, label="prepare linked pack assets")

    def _job_materialize_links(self, p, ctx, budget, job):
        pid = job["project_id"]
        try:
            links = [l for l in self.ws.list_links(pid)
                     if not (self.ws.linked_cache_dir(pid, l["id"]) / "asset.json").is_file() and self._link_mounted(l)]
            done, failed = 0, {}
            for i, l in enumerate(links):
                ctx.check_cancel()
                ctx.progress(i / max(1, len(links)), f"{l.get('name') or l['item_id']} ({i + 1}/{len(links)})")
                try:
                    self._materialize_link(l)
                    done += 1
                except (StudioError, OSError, ValueError) as e:
                    failed[l["id"]] = str(e)
            return {"materialized": done, "failed": failed}
        finally:
            self.__dict__.get("_mat_pending", set()).discard(pid)

    def import_pack(self, pid: str, pack: str, item_ids: list[str] | None = None, *, tags=None, query: str | None = None,
                    options: dict | None = None, force: bool = False, link: bool = True, ctx=None) -> dict:
        """Add items of a mounted source to a project. Default: **linked** (a reference; frames are a cache outside the
        project, hidden while the source is unmounted). link=False stores an owned copy — only for redistributable
        sources. Characters get a character record (tagged with the source) and their actions are linked to it.
        Items already in the project are skipped unless `force`."""
        from .assets import sources as src
        from .util import slug
        s = src.get(pack, self.cfg)
        if s.adapter == "layered_character":
            raise StudioError(f"{pack} is a generator base, not an importable pack", code="bad_request")
        if not s.mounted:
            raise StudioError(f"Asset pack {pack} is not installed. Run: python scripts/setup_asset_packs.py <zip>",
                              code="pack_missing")
        if not link and not s.redistributable:
            raise StudioError(f"{pack} may not be redistributed, so it can only be linked, not copied into a project",
                              code="not_redistributable")
        opts = src.options(s, options)
        lst = src.items(s, opts, tags=tags, query=query)
        if item_ids:
            want = list(dict.fromkeys(item_ids))
            by_id = {i["id"]: i for i in (lst if not (tags or query) else src.items(s, opts))}
            missing = [i for i in want if i not in by_id]
            if missing:
                raise StudioError(f"Unknown items in {pack}: {missing}")
            lst = [by_id[i] for i in want]
        if not lst:
            raise StudioError("No pack items match the filter")
        existing = {}
        for a in self.ws.list_assets(pid):
            if (a.get("link") or {}).get("source_id") == pack:
                existing[a["link"]["item_id"]] = a["id"]
            imp = (a.get("processing") or {}).get("import") or {}
            if imp.get("pack") == pack and a.get("animation") and a.get("ownership") != "linked":
                existing[imp.get("pack_item")] = a["id"]   # an interrupted import (no frames yet) does not count
        chars = {c["name"]: c for c in self.ws.list_characters(pid, include_unmounted=True)}
        done, skipped, made_chars = [], [], []
        for n, it in enumerate(lst):
            if ctx:
                ctx.check_cancel()
                ctx.progress(n / len(lst), f"{pack}: {it['name']} ({n + 1}/{len(lst)})")
            if it["id"] in existing and not force:
                skipped.append(it["id"])
                continue
            cid = None
            ch = it.get("character")
            if ch:
                c = chars.get(ch["name"])
                if c is None:
                    c = self.ws.create_character(pid, ch["name"], direction_mode="side2", description=ch.get("description", ""),
                                                 visual_style=f"{s.title} — {s.license}", camera="side")
                    c["source_id"] = s.id
                    write_json(self.ws.char_dir(pid, c["id"]) / "character.json", c)
                    chars[ch["name"]] = c
                    made_chars.append(c["id"])
                cid = c["id"]
            if link:
                aid = slug(it["name"]) + "-" + new_id()[:6]
                rec = {"schema": "link/1", "id": aid, "project_id": pid, "source_id": s.id, "item_id": it["id"],
                       "options": opts, "fingerprint": src.fingerprint(s, it), "name": it["name"], "type": it["type"],
                       "tags": it["tags"], "character_id": cid, "status": "draft", "created_at": now()}
                self.ws.save_link(rec)
                try:
                    self._pack_asset(pid, s, it, opts, cid, aid=aid)
                except Exception:
                    self.ws.link_path(pid, aid).unlink(missing_ok=True)
                    raise
                done.append(aid)
            else:
                done.append(self._pack_asset(pid, s, it, opts, cid)["id"])
        if ctx:
            ctx.progress(1.0, f"{pack}: added {len(done)}, skipped {len(skipped)}")
        return {"pack": pack, "imported": done, "skipped": skipped, "characters": made_chars,
                "ownership": "linked" if link else "owned"}

    def fork_asset(self, pid: str, aid: str, name: str | None = None) -> dict:
        """Editable (owned) copy of a linked asset; the copy records derived_from and keeps the source licence note."""
        a = self.ws.get_asset(pid, aid)
        if a.get("ownership") != "linked":
            raise StudioError(f"{aid} is already an owned asset", code="bad_request")
        from .util import slug
        new = slug(name or a["name"]) + "-" + new_id()[:6]
        dst = self.ws.project_dir(pid) / "assets" / new
        shutil.copytree(self.ws.linked_cache_dir(pid, aid), dst, ignore=shutil.ignore_patterns("versions"))
        (dst / "versions").mkdir(exist_ok=True)
        b = dict(a, id=new, name=name or f"{a['name']} (edit)", versions=[], ownership="owned",
                 derived_from={"asset_id": aid, **a["link"], "at": now()})
        b.pop("link", None)
        write_json(dst / "asset.json", b)
        return self.ws.save_asset(b, snapshot_note=f"editable copy of linked {aid}")

    def migrate_pack_links(self, pid: str, confirm: bool = False) -> dict:
        """Turn owned copies of pack items (made before 0.10) into links; the copied frames go to the workspace trash.
        Without confirm this only reports what would change."""
        from .assets import sources as src
        plan = []
        for a in self.ws.list_assets(pid):
            imp = (a.get("processing") or {}).get("import") or {}
            if a.get("ownership") == "linked" or imp.get("kind") != "pack":
                continue
            edited = any(v.get("note") not in ("created",) for v in a.get("versions", []))
            plan.append({"asset_id": a["id"], "source_id": imp.get("pack"), "item_id": imp.get("pack_item"),
                         "name": a["name"], "edited": edited,
                         "mounted": self._source_mounted(imp.get("pack") or "")})
        todo = [x for x in plan if not x["edited"]]
        if not confirm:
            return {"project": pid, "would_link": [x["asset_id"] for x in todo],
                    "kept_owned_edited": [x["asset_id"] for x in plan if x["edited"]], "confirm": False}
        moved = []
        for x in todo:
            a = self.ws.get_asset(pid, x["asset_id"])
            imp = a["processing"]["import"]
            rec = {"schema": "link/1", "id": a["id"], "project_id": pid, "source_id": imp["pack"], "item_id": imp["pack_item"],
                   "options": imp.get("options") or {}, "fingerprint": None, "name": a["name"], "type": a["type"],
                   "tags": a.get("tags", []), "character_id": a.get("character_id"), "status": a.get("status"),
                   "manual": (a.get("qa") or {}).get("manual"), "created_at": a.get("created_at"), "migrated_at": now()}
            if x["mounted"]:
                s = src.get(imp["pack"], self.cfg)
                try:
                    rec["fingerprint"] = src.fingerprint(s, src.find_item(s, imp["pack_item"], rec["options"]))
                except StudioError:
                    pass
            self.ws.delete_asset(pid, a["id"])          # moves the copied frames to <workspace>/tmp/trash
            self.ws.save_link(rec)
            moved.append(a["id"])
        for c in self.ws.list_characters(pid, include_unmounted=True):
            vs = c.get("visual_style", "")
            for s in src.discover(self.cfg).values():
                if not c.get("source_id") and s.title and vs.startswith(s.title + " — "):
                    c["source_id"] = s.id
                    write_json(self.ws.char_dir(pid, c["id"]) / "character.json", c)
        return {"project": pid, "linked": moved, "kept_owned_edited": [x["asset_id"] for x in plan if x["edited"]],
                "confirm": True}

    def retag(self, pid: str) -> dict:
        """Add the current tags to existing assets: builder tags for Pixel Forge assets, item tags for pack imports.
        Tags are only added (hand-added tags stay); non-English tags are dropped by the save."""
        from . import packs
        changed = []
        for a in self.ws.list_assets(pid):
            proc = a.get("procedural") or {}
            imp = (a.get("processing") or {}).get("import") or {}
            extra = []
            if proc.get("builder"):
                extra = builder_tags(proc["builder"], proc.get("params"))
            elif a.get("ownership") == "linked" or imp.get("kind") == "pack":
                lk = a.get("link") or {"source_id": imp.get("pack"), "item_id": imp.get("pack_item"), "options": imp.get("options")}
                try:
                    extra = packs.find_item(lk["source_id"], lk["item_id"], lk.get("options"), cfg=self.cfg)["tags"]
                except StudioError:
                    extra = []
            new = list(dict.fromkeys(list(a.get("tags") or []) + extra))
            if new != a.get("tags"):
                a["tags"] = new
                self.ws.save_asset(a)
                changed.append(a["id"])
        return {"project": pid, "retagged": changed}

    def pack_thumbnail(self, pack: str, item_id: str, options: dict | None = None) -> Path:
        """Cached preview frame (middle frame, max 128 px) of a pack item for the import browser."""
        import hashlib
        from . import packs
        it = packs.find_item(pack, item_id, options, cfg=self.cfg)
        root = packs.pack_root(pack, cfg=self.cfg)
        key = hashlib.sha1(f"{root}|{pack}|{item_id}|{sorted((options or {}).items())}".encode()).hexdigest()[:16]
        out = self.ws.root / "cache" / "packs" / f"{key}.png"
        if not out.is_file():
            frames = packs.load(it, options, cfg=self.cfg)["frames"]
            from .processing.frames import alpha_bbox
            nonempty = [im for im, _ in frames if alpha_bbox(im, 16)] or [frames[0][0]]
            im = nonempty[len(nonempty) // 2]
            b = alpha_bbox(im, 16)
            if b and it["type"] != "tileset" and not it["id"].startswith("scene/"):
                im = im.crop(b)
            im = im.copy()
            if max(im.size) > 128:
                im.thumbnail((128, 128), Image.NEAREST)
            out.parent.mkdir(parents=True, exist_ok=True)
            im.save(out)
        return out

    # ------------------------------------------------------------------ Motion Studio
    def import_knight_sample(self, pid: str, character_id: str, actions: list[str] | None = None, mode: str = "pixel") -> list[dict]:
        """Bring the bundled knight sample (whole-character, side view, right-facing; AI-generated) into the studio."""
        mapping = {"idle": "idle", "run": "run", "dash": "dash", "light": "combo_attack", "heavy": "attack", "jump": "jump",
                   "hurt": "hit", "knockdown": "death"}
        out = []
        for meta in adapters.knight_actions():
            if actions and meta["id"] not in actions:
                continue
            frames, durs, _ = adapters.knight_frames(meta["id"])
            pv = meta["pivot"]
            ev = []
            a = create_animation_asset(
                self.ws, pid, f"Knight {meta['id']}", list(zip(frames, durs)), anim_name=meta["id"], direction="right", mode=mode,
                params={"mode": mode, "anchor": "source", "padding": 2, "canvas": list(meta["frame_size"]), "pivot": list(pv),
                        "source_pivot": list(pv)},
                provider={"id": "knight-sample", "kind": "ai_generated_sample", "is_test_fixture": False,
                          "details": {"source": f"samples/knight/{meta['id']}/atlas.png",
                                      "provenance": "Pixel Atelier knight sample: generated with Codex built-in imagegen and processed by Pixel Atelier (see samples/knight/NOTICE.md)",
                                      "sample_pivot": pv}},
                character_id=character_id, template=None, origin="generated",
                source_file=Path(meta["atlas_path"]), source_rects=[f["rect"] for f in meta["frames"]],
                events=[], loop=meta["id"] in ("idle", "run"), tags=["sample", "knight", f"action:{mapping.get(meta['id'], meta['id'])}"])
            out.append(a)
        return out

    def generate(self, pid: str, provider_id: str, *, kind: str = "keyframes", character_id: str | None = None,
                 template: str = "idle", direction: str = "none", workflow_id: str | None = None, params: dict | None = None,
                 reference: str | None = None, layout: dict | None = None, mode: str | None = None, note: str = "",
                 name: str | None = None, ctx=None, budget=None, prompt_language: str | None = None) -> dict:
        """Reference-driven generation. kind: master_candidate | keyframes (sheet -> animation)."""
        from .providers.base import JobContext
        ctx = ctx or JobContext()
        prov, provider_id, workflow_id, params = self._generator("reference" if kind == "master_candidate" else "actions", provider_id, workflow_id, params)
        c = self.ws.get_character(pid, character_id) if character_id else None
        mode = mode or (c["art_style"] if c else "pixel")
        refs = []
        if reference:
            refs.append(Path(reference))
        elif c:
            m = c["masters"].get(direction) or c["masters"].get("primary") or next(iter(c["masters"].values()), None)
            if m:
                refs.append(self.ws.char_dir(pid, c["id"]) / m["file"])
        lang = prompt_language or self.ws.get_project(pid).get("prompt_language") or self.cfg.prompt_language
        if kind == "master_candidate":
            pr = build_master_prompt(c, direction if direction != "none" else "south", lang) if c else {"positive": note, "negative": ""}
        else:
            pr = build_keyframe_prompt(c, template, direction, mode, note=note, language=lang) if c else {"positive": note or template, "negative": ""}
        if budget is not None and prov.counts_toward_budget:
            budget.spend(1)
        out = self.ws.root / "tmp" / new_id("gen")
        req = GenerationRequest(kind, dict(params or {}), pr["positive"], pr.get("negative", ""), refs,
                                (params or {}).get("seed"), workflow_id, out)
        res = self.flow.call(prov, req, ctx, pid, "reference" if kind == "master_candidate" else "actions")
        fixture = res.is_test_fixture or bool(res.metadata.get("is_test_fixture"))
        pmeta = {"id": provider_id, "kind": prov.kind, "is_test_fixture": fixture, "details": res.metadata}
        if kind == "master_candidate":
            if not c:
                raise StudioError("master_candidate requires a character")
            for img in res.images:
                self.ws.add_character_image(pid, c["id"], img, "candidate", direction if direction != "none" else "primary",
                                            note=pr["positive"][:200], is_test_fixture=fixture)
            shutil.rmtree(out, ignore_errors=True)
            return {"character": self.ws.get_character(pid, c["id"]), "provider": pmeta}
        lay = layout or {"method": "auto"}
        asset = self.import_file(pid, res.images[0], name=name or f"{(c or {}).get('name', 'gen')} {template} {direction}", mode=mode,
                                 slicing=lay, background={"method": "auto"} if lay.get("remove_background", True) else None,
                                 anim_name=template, direction=direction, character_id=character_id, template=template,
                                 provider=pmeta, origin="fixture" if fixture else "generated")
        asset["prompt"] = {"positive": pr["positive"], "negative": pr.get("negative", ""), "template": template}
        asset["reference_images"] = [str(p) for p in refs]
        for f in asset["animation"]["frames"]:
            f["generation"] = {"provider": provider_id, "workflow_id": workflow_id, "is_test_fixture": fixture,
                               "prompt_id": res.metadata.get("prompt_id")}
        if fixture:
            asset["tags"] = sorted(set(asset["tags"] + ["test-fixture"]))
        self.ws.save_asset(asset)
        shutil.rmtree(out, ignore_errors=True)
        check_asset(self.ws, asset)
        return self.ws.get_asset(pid, asset["id"])

    # ------------------------------------------------------------------ Motion Studio: action plans (sequential action frames)
    def prompt_language(self, pid: str, override: str | None = None) -> str:
        return override or self.ws.get_project(pid).get("prompt_language") or self.cfg.prompt_language

    def reference_for(self, pid: str, c: dict, direction: str = "none") -> Path | None:
        m = c["masters"]
        hit = m.get(direction) or m.get("right") or m.get("east") or m.get("south") or m.get("primary") or next(iter(m.values()), None)
        return self.ws.char_dir(pid, c["id"]) / hit["file"] if hit else None

    def create_character_from_reference(self, pid: str, name: str, image: Path, *, art_style: str = "pixel", view: str = "side",
                                        description: str = "") -> dict:
        """One step for the guided flow: create the character and lock the uploaded image as its master."""
        mode = "side2" if view == "side" else "four"
        c = self.ws.create_character(pid, name, mode, art_style, description=description,
                                     camera="side" if view == "side" else "three_quarter")
        direction = "right" if view == "side" else "south"
        c = self.ws.add_character_image(pid, c["id"], Path(image), "candidate", direction, note="reference (uploaded)")
        c = self.ws.review_candidate(pid, c["id"], c["candidates"][-1]["id"], "approved", "reference uploaded in guided flow")
        return c

    # ---- start option 2: describe the character -> generated reference candidates -> pick one
    def create_character_from_description(self, pid: str, name: str, description: str, *, art_style: str = "pixel",
                                          view: str = "side", visual_style: str = "") -> dict:
        if not str(description or "").strip():
            raise StudioError("Describe the character first", code="no_description")
        mode = "side2" if view == "side" else "four"
        return self.ws.create_character(pid, name, mode, art_style, description=str(description).strip()[:2000],
                                        visual_style=str(visual_style or "")[:400], camera="side" if view == "side" else "three_quarter")

    @staticmethod
    def reference_prompt(c: dict, lang: str = "en", note: str = "") -> dict:
        from .prompts import BASE_NEGATIVE, BASE_NEGATIVE_ZH, STYLE_TEXT, STYLE_TEXT_ZH, character_block, character_block_zh
        side = c.get("direction_mode") == "side2"
        mode = c.get("art_style", "pixel")
        if str(lang).startswith("zh"):
            view = "侧视，朝右" if side else "四分之三正面，朝向镜头偏下"
            pos = (f"{character_block_zh(c)} 2D 游戏角色设定参考图：只有一名完整角色，全身，{view}，自然的准备站姿，手持自己的武器/道具，"
                   f"全身完整可见，四周留白。画风：{'；'.join(x for x in (c.get('visual_style'), STYLE_TEXT_ZH[mode]) if x)}。"
                   "输出真实透明背景，没有地面、阴影、文字或边框。" + (f"本轮修改：{note}" if note else ""))
            return {"positive": pos, "negative": BASE_NEGATIVE_ZH}
        view = "side view facing right" if side else "three-quarter front view facing down-camera"
        pos = (f"{character_block(c)} Character reference for a 2D game: ONE complete character, full body, {view}, neutral ready "
               f"stance holding its own weapon/props, whole body visible with empty margin. "
               f"Style: {'; '.join(x for x in (c.get('visual_style'), STYLE_TEXT[mode]) if x)}. Real transparent background, no floor, shadow, text or frame." + (f" Revision: {note}" if note else ""))
        return {"positive": pos, "negative": BASE_NEGATIVE}

    def generate_reference_candidates(self, pid: str, cid: str, provider_id: str, count: int = 4, note: str = "",
                                      workflow_id: str | None = None, params: dict | None = None, ctx=None, budget=None) -> dict:
        """Generate `count` reference candidates from the character description (no reference image needed)."""
        from .providers.base import JobContext
        ctx = ctx or JobContext()
        c = self.ws.get_character(pid, cid)
        count = max(1, min(8, int(count)))
        prov, provider_id, workflow_id, params = self._generator("reference", provider_id, workflow_id, params)
        pr = self.reference_prompt(c, self.prompt_language(pid), note)
        direction = "right" if c["direction_mode"] == "side2" else "south"
        params = dict(params or {})
        if prov.family == "comfyui":
            workflow_id = workflow_id or "sd-text-to-image"
        made, failed = [], []
        for i in range(count):
            ctx.check_cancel()
            if budget is not None and prov.counts_toward_budget:
                budget.spend(1)
            ctx.progress(i / count, f"reference candidate {i + 1}/{count} via {provider_id}")
            out = self.ws.root / "tmp" / new_id("ref")
            p = dict(params)
            if prov.grid_reference:
                p["seed"] = int(p.get("seed", 1000)) + i * 7919
            if provider_id == "mock":
                p.setdefault("fixture", "knight_poster")
            try:
                res = self.flow.call(prov, GenerationRequest("master_candidate", p, pr["positive"], pr["negative"], [], p.get("seed"),
                                                             workflow_id, out), ctx, pid, "reference")
                fixture = res.is_test_fixture or bool(res.metadata.get("is_test_fixture"))
                for img in res.images[:1]:
                    c = self.ws.add_character_image(pid, cid, img, "candidate", direction,
                                                    note=("generated: " + (note or "from description"))[:200], is_test_fixture=fixture)
                    made.append(c["candidates"][-1]["id"])
            except GenerationError as e:
                failed.append(str(e))
                if e.code == "provider_unavailable":
                    raise
            finally:
                shutil.rmtree(out, ignore_errors=True)
        if not made:
            raise GenerationError("No reference candidate was generated: " + "; ".join(failed)[:800], "execution_error")
        return {"character_id": cid, "candidates": made, "failed": failed, "prompt": pr["positive"]}

    def pick_reference(self, pid: str, cid: str, cand_id: str) -> dict:
        """Lock a generated candidate as the character reference (replaces an earlier locked one, keeping history)."""
        c = self.ws.get_character(pid, cid)
        cand = next((x for x in c["candidates"] if x["id"] == cand_id), None)
        if not cand:
            raise StudioError("Unknown candidate")
        if c["masters"].get(cand["direction"], {}).get("locked"):
            return self.ws.replace_master(pid, cid, cand["direction"], cand_id, "picked a new generated reference")
        return self.ws.review_candidate(pid, cid, cand_id, "approved", "picked as reference")

    def set_character_reference(self, pid: str, cid: str, image: Path) -> dict:
        """Replace the reference used for action generation (keeps history; explicit replace of a locked master)."""
        c = self.ws.get_character(pid, cid)
        direction = "right" if c["direction_mode"] == "side2" else "south"
        c = self.ws.add_character_image(pid, cid, Path(image), "candidate", direction, note="reference (uploaded)")
        cand = c["candidates"][-1]["id"]
        if c["masters"].get(direction, {}).get("locked"):
            return self.ws.replace_master(pid, cid, direction, cand, "new reference uploaded in guided flow")
        return self.ws.review_candidate(pid, cid, cand, "approved", "reference uploaded in guided flow")

    def write_action_prompts(self, pid: str, cid: str, method: str = "template", action_ids: list[str] | None = None,
                             language: str | None = None, ctx=None) -> dict:
        c = self.ws.get_character(pid, cid)
        ref = self.reference_for(pid, c)
        if method == "auto":
            method = self.flow.load()["routes"]["prompts"] or "template"
        writer = None
        if method not in ("template", "codex"):
            from . import connections
            conn = next((x for x in connections.load(self.cfg) if x["id"] == method and x["type"] == "openai_chat"), None)
            if not conn:
                raise StudioError("method must be template, codex or a text connection", code="bad_request")
            from .providers.base import JobContext
            from .providers.custom import cancellable, chat_text
            key = connections.key_for(conn)
            writer = lambda text, images: cancellable(  # noqa: E731
                lambda: chat_text(conn, key, text, images), ctx or JobContext(), conn["name"])
        return action_plans.write_prompts(self.ws, pid, cid, method, writer=writer, action_ids=action_ids, reference=ref, mode=c["art_style"],
                                          lang=self.prompt_language(pid, language), codex_bin=self.cfg.codex_bin,
                                          timeout=self.cfg.codex_timeout, cancel_check=ctx.check_cancel if ctx else None)

    def default_strip_workflow(self) -> str:
        ids = {w["id"] for w in self.registry.workflows.list()}
        return "sd-character-reference" if "sd-character-reference" in ids else "sd-image-to-image"

    @staticmethod
    def strip_reference(ref: Path, n: int, out_dir: Path, mode: str = "pixel", cell: int | None = None,
                        cols: int | None = None, rows: int | None = None) -> Path:
        """ComfyUI img2img input: the reference repeated in every grid cell on white, so the model keeps the identity
        and only changes the pose per cell (denoise controls how much)."""
        cols, rows = (cols, rows) if cols and rows else (n, 1)
        with Image.open(ref) as im:
            r = im.convert("RGBA")
        r = r.crop(r.getchannel("A").getbbox() or (0, 0, r.width, r.height))
        cell = int(cell or max(64, min(512, (2048 // max(1, cols, rows)) // 8 * 8)))
        k = min(cell * 0.7 / r.width, cell * 0.75 / r.height)
        r = r.resize((max(1, round(r.width * k)), max(1, round(r.height * k))), Image.NEAREST if mode == "pixel" else Image.LANCZOS)
        strip = Image.new("RGBA", (cell * cols, cell * rows), (255, 255, 255, 255))
        for i in range(n):
            cx, cy = i % cols, i // cols
            strip.alpha_composite(r, (cx * cell + (cell - r.width) // 2, cy * cell + round(cell * 0.9) - r.height))
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / "strip_reference.png"
        strip.convert("RGB").save(p)
        return p

    def sheet_palette(self, pid: str, c: dict, size: int, target_height: int) -> list[str] | None:
        """Character palette from the locked reference (cached per reference file and size)."""
        if c["art_style"] != "pixel":
            return None
        ref = self.reference_for(pid, c)
        if ref is None or not ref.is_file():
            return None
        cache = self.ws.char_dir(pid, c["id"]) / "sheet_palette.json"
        key = {"ref": ref.name, "size": size, "mtime": int(ref.stat().st_mtime)}
        if cache.is_file():
            data = read_json(cache)
            if data.get("key") == key:
                return data["palette"]
        with Image.open(ref) as im:
            pal = reference_palette(im, size, target_height)
        write_json(cache, {"key": key, "palette": pal})
        return pal

    @staticmethod
    def action_canvas(target_height: int) -> tuple[list[int], list[int]]:
        """Fixed per-character frame canvas + pivot (feet on the ground line), like Pixel Atelier's frameSize/pivot."""
        w, h = round(target_height * 2.5), round(target_height * 1.75)
        w += w % 2
        return [w, h], [w // 2, h - max(3, target_height // 16)]

    def build_action_frames(self, sheet: Image.Image, a: dict, settings: dict, palette) -> tuple[list[Image.Image], dict]:
        cols, rows = action_plans.layout(a)
        return process_sheet(sheet, int(a["frames"]), cols, rows,
                             {"target_height": settings["target_height"], "palette": palette,
                              "scale_ref": "median" if a.get("loop") else "first"})

    def generate_action(self, pid: str, cid: str, action_id: str, provider_id: str, workflow_id: str | None = None,
                        params: dict | None = None, ctx=None, budget=None) -> dict:
        """Generate every frame of one action as ONE sprite sheet (fixed grid), cut + clean it locally, and store it.
        A sheet that fails the automatic checks is regenerated up to `settings.max_retries` times."""
        from .providers.base import JobContext
        ctx = ctx or JobContext()
        c = self.ws.get_character(pid, cid)
        plan = action_plans.load_plan(self.ws, pid, cid)
        settings = action_plans.plan_settings(plan)
        a = action_plans.get_action(plan, action_id)
        prov, provider_id, workflow_id, params = self._generator("actions", provider_id, workflow_id, params)
        mode = c["art_style"]
        lang = plan.get("language") or self.prompt_language(pid)
        if not a["prompt"]:
            pr = action_plans.strip_prompt(c, plan, a, mode, lang)
            a.update(prompt=pr["positive"], negative=pr["negative"], prompt_source="template")
        ref = self.reference_for(pid, c, a["direction"])
        if ref is None and provider_id != "mock":
            raise StudioError("Add a reference image for this character first", code="no_reference")
        a["status"] = "generating"
        action_plans.save_plan(self.ws, pid, cid, plan)
        cols, rows = action_plans.layout(a)
        n = int(a["frames"])
        palette = self.sheet_palette(pid, c, settings["palette_size"], settings["target_height"])
        out = self.ws.root / "tmp" / new_id("act")
        params = dict(params or {})
        refs = [ref] if ref else []
        if prov.grid_reference and ref:
            strip = self.strip_reference(ref, n, out, mode, params.pop("cell", None), cols, rows)
            params.setdefault("denoise", 0.62)
            refs = [strip]
            if prov.family == "comfyui":
                workflow_id = workflow_id or self.default_strip_workflow()
                params["reference_image"], refs = str(strip), []
        if provider_id == "mock":
            params.setdefault("sheet_layout", {"cols": cols, "rows": rows, "frames": n, "preset": a.get("preset") or a["id"]})
        attempts, frames, rec, res, sheet_path = [], None, None, None, None
        max_attempts = settings["max_retries"] + 1
        try:
            for attempt in range(max_attempts):
                ctx.check_cancel()
                if budget is not None and prov.counts_toward_budget:
                    budget.spend(1)
                note = ""
                if attempts:
                    last = "; ".join(i["msg"] for i in attempts[-1]["issues"] if i["severity"] == "error")[:400]
                    note = (f"\n本轮修改（第 {attempt + 1} 次）：上一张图不合格（{last}）。严格按 {cols} 列 × {rows} 行画满 {n} 格，每格一个完整角色，大小一致。"
                            if str(lang).startswith("zh") else
                            f"\nRevision (attempt {attempt + 1}): the previous sheet failed checks ({last}). Draw exactly {n} cells in the "
                            f"{cols} x {rows} grid, one complete character per cell, all the same size.")
                ctx.progress(0.02 + 0.9 * attempt / max_attempts,
                             f"{a['name']}: {n}-frame sheet ({cols}x{rows}) via {provider_id}" + (f" — retry {attempt}" if attempt else ""))
                res = self.flow.call(prov, GenerationRequest("action_strip", params, a["prompt"] + note, a["negative"], refs, params.get("seed"),
                                                             workflow_id, out / f"try{attempt}"), ctx, pid, "actions")
                fixture = res.is_test_fixture or bool(res.metadata.get("is_test_fixture"))
                sheet_path = res.images[0]
                with Image.open(sheet_path) as im:
                    sheet = im.convert("RGBA")
                try:
                    frames, rec = self.build_action_frames(sheet, a, settings, palette)
                except SheetRejected as e:
                    frames, rec = None, e.record
                status = rec.get("qa", {}).get("status", "retry")
                attempts.append({"attempt": attempt + 1, "status": status, "issues": rec.get("qa", {}).get("issues", []),
                                 "step": rec.get("step")})
                if frames is not None and status == "pass":
                    break
                if fixture:  # identical fixture every time: retrying cannot help
                    break
                if attempt + 1 < max_attempts:
                    ctx.progress(0.02 + 0.9 * (attempt + 1) / max_attempts, f"{a['name']}: sheet rejected, regenerating")
            if frames is None:
                msg = "; ".join(i["msg"] for i in attempts[-1]["issues"] if i["severity"] == "error") or "sheet could not be cut"
                raise GenerationError(f"{a['name']}: generated sheet rejected after {len(attempts)} attempt(s): {msg}", "sheet_rejected")
            canvas, pivot = self.action_canvas(settings["target_height"])
            tpl = TEMPLATES.get(a.get("preset") or "") or {}
            durs = list(tpl["durations"]) if tpl and len(tpl.get("durations", [])) == n else [100] * n
            norm = {"mode": mode, "anchor": "ground_torso" if a.get("loop") else "ground", "canvas": canvas, "pivot": pivot,
                    "padding": 2, **({"palette": palette} if palette else {})}
            pmeta = {"id": provider_id, "kind": prov.kind, "is_test_fixture": fixture,
                     "details": {k: v for k, v in res.metadata.items() if k != "events"}}
            asset = create_animation_asset(
                self.ws, pid, f"{c['name']} — {a['name']}", list(zip(frames, durs)), anim_name=a["id"], direction=a["direction"],
                mode=mode, params=norm, provider=pmeta, character_id=cid, template=a["preset"], source_file=sheet_path,
                source_rects=[f["sheet_rect"] for f in rec["frames"]], origin="fixture" if fixture else "generated",
                loop=bool(a["loop"]), durations=durs, processing_note={"sheet": rec, "attempts": attempts})
        except Exception:
            plan = action_plans.load_plan(self.ws, pid, cid)
            action_plans.get_action(plan, action_id)["status"] = "failed"
            action_plans.save_plan(self.ws, pid, cid, plan)
            raise
        finally:
            shutil.rmtree(out, ignore_errors=True)
        layout_note = f"grid {cols}x{rows}"
        asset["prompt"] = {"positive": a["prompt"], "negative": a["negative"], "template": a["preset"] or a["id"]}
        asset["action"] = {"character_id": cid, "action_id": a["id"], "name": a["name"], "description": a["description"],
                           "poses": a["poses"], "prompt_source": a["prompt_source"], "layout": layout_note, "frames_requested": n,
                           "grid": [cols, rows], "sheet_qa": rec["qa"], "attempts": attempts, "settings": settings}
        asset["reference_images"] = [str(ref)] if ref else []
        for f in asset["animation"]["frames"]:
            f["generation"] = {"provider": provider_id, "workflow_id": workflow_id, "is_test_fixture": fixture,
                               "prompt_id": res.metadata.get("prompt_id")}
        asset["tags"] = sorted(set(asset["tags"] + [f"action:{a['id']}"] + (["test-fixture"] if fixture else [])
                                   + (["needs-review"] if rec["qa"]["status"] != "pass" else [])))
        self.ws.save_asset(asset)
        check_asset(self.ws, asset)
        plan = action_plans.load_plan(self.ws, pid, cid)
        pa = action_plans.get_action(plan, action_id)
        pa.update(asset_id=asset["id"], status="generated", attempts=(pa.get("attempts") or []) + [asset["id"]])
        action_plans.save_plan(self.ws, pid, cid, plan)
        return self.ws.get_asset(pid, asset["id"])

    def recut_action(self, pid: str, aid: str, settings: dict | None = None) -> dict:
        """Re-cut a generated action from its preserved sheet with new settings (e.g. another target height).
        Hand edits (patches) are kept and re-applied; they are flagged stale when the scale changed."""
        a = self.ws.get_asset(pid, aid)
        if not a.get("action") or "sheet" not in a.get("processing", {}):
            raise StudioError("Only actions generated as a sheet can be re-cut")
        d = self.ws.asset_dir(pid, aid)
        src = next((d / f["path"] for f in a.get("source_files", []) if f.get("role") == "original"), None)
        if src is None or not src.is_file():
            raise StudioError("The original sheet of this action is missing")
        st = {**a["action"].get("settings", action_plans.DEFAULT_SETTINGS), **(settings or {})}
        st = action_plans.plan_settings({"settings": st})
        c = self.ws.get_character(pid, a["character_id"]) if a.get("character_id") else None
        palette = self.sheet_palette(pid, c, st["palette_size"], st["target_height"]) if c else None
        cols, rows = a["action"].get("grid") or action_plans.layout({"frames": len(a["animation"]["frames"])})
        n = a["action"].get("frames_requested") or len(a["animation"]["frames"])
        with Image.open(src) as im:
            sheet = im.convert("RGBA")
        frames, rec = process_sheet(sheet, n, cols, rows, {"target_height": st["target_height"], "palette": palette,
                                                          "scale_ref": a["processing"]["sheet"]["params"].get("scale_ref", "first")})
        fr = a["animation"]["frames"]
        if len(frames) != len(fr):
            raise StudioError("Frames were added or removed after generation; re-cut is only possible with the original frame count")
        self.ws._snapshot(a, d, "before re-cut")
        for f, im in zip(fr, frames):
            im.save(d / f["source_file"])
        canvas, pivot = self.action_canvas(st["target_height"])
        a["processing"]["sheet"] = rec
        a["action"]["settings"] = st
        a["action"]["sheet_qa"] = rec["qa"]
        self.ws.save_asset(a)
        return reprocess(self.ws, a, {"canvas": canvas, "pivot": pivot, **({"palette": palette} if palette else {})})

    def regenerate_frame(self, pid: str, aid: str, index: int, provider_id: str, workflow_id: str | None = None,
                         params: dict | None = None, note: str = "", ctx=None, budget=None) -> dict:
        """Selective regeneration of one frame using the character master + the current frame as references."""
        from .providers.base import JobContext
        a = self.ws.get_asset(pid, aid)
        anim = a["animation"]
        prov, provider_id, workflow_id, params = self._generator("frames", provider_id, workflow_id, params)
        if budget is not None and prov.counts_toward_budget:
            budget.spend(1)
        c = self.ws.get_character(pid, a["character_id"]) if a.get("character_id") else None
        refs = [frame_path(self.ws, a, anim["frames"][index], source=True)]
        if c and c["masters"]:
            m = c["masters"].get(anim["direction"]) or next(iter(c["masters"].values()))
            refs.insert(0, self.ws.char_dir(pid, c["id"]) / m["file"])
        tpl = anim.get("template") if anim.get("template") in TEMPLATES else "idle"
        lang = self.ws.get_project(pid).get("prompt_language") or self.cfg.prompt_language
        if c and a.get("action"):
            plan = action_plans.load_plan(self.ws, pid, c["id"])
            pa = next((x for x in plan["actions"] if x["id"] == a["action"]["action_id"]), None) or {
                **a["action"], "id": a["action"]["action_id"], "frames": len(anim["frames"]), "direction": anim["direction"]}
            pr = action_plans.frame_prompt(c, plan, pa, index, a["art_style"], plan.get("language") or lang)
            if note:
                pr["positive"] += (" 本轮修改：" if str(lang).startswith("zh") else " Revision: ") + note
        elif c:
            pr = build_keyframe_prompt(c, tpl, anim["direction"], a["art_style"], frame_index=min(index, len(TEMPLATES[tpl]["poses"]) - 1),
                                       note=note, language=lang)
        else:
            pr = {"positive": note, "negative": ""}
        out = self.ws.root / "tmp" / new_id("regen")
        if prov.family == "comfyui" and not workflow_id:
            workflow_id = "sd-image-to-image"
        res = self.flow.call(prov, GenerationRequest("pose_keyframe", dict(params or {}), pr["positive"], pr["negative"], refs, None, workflow_id, out),
                             ctx or JobContext(), pid, "frames")
        with Image.open(res.images[0]) as im:
            img = im.convert("RGBA")
        bg = remove_background(img, mode=a["art_style"])[0] if img.getchannel("A").getextrema()[0] == 255 else img
        fixture = res.is_test_fixture or bool(res.metadata.get("is_test_fixture"))
        a = replace_frame(self.ws, a, index, bg, origin="fixture" if fixture else "generated",
                          generation={"provider": provider_id, "workflow_id": workflow_id, "is_test_fixture": fixture,
                                      "prompt": pr["positive"][:500], "metadata": {k: v for k, v in res.metadata.items() if k != "events"}})
        if fixture:
            a["provider"]["is_test_fixture"] = True
            self.ws.save_asset(a)
        shutil.rmtree(out, ignore_errors=True)
        return a

    # ------------------------------------------------------------------ hybrid + export
    def hybrid(self, pid: str, character_aid: str, effect_aid: str, anchor_event: str | None = "hit",
               offset=(0, 0), start_ms: int = 0, event_offset_ms: int = 0) -> dict:
        a = self.ws.get_asset(pid, character_aid)
        return add_layer(self.ws, a, effect_aid, role="effect", offset=offset, z=1, start_ms=start_ms, anchor_to_event=anchor_event,
                         event_offset_ms=event_offset_ms)

    def export(self, pid: str, asset_ids: list[str], **kw) -> dict:
        return export_assets(self.ws, pid, asset_ids, **kw)

    def contact_sheet_png(self, pid: str, aid: str, scale: int = 2) -> Image.Image:
        from .animation import load_frames
        a = self.ws.get_asset(pid, aid)
        return contact_sheet([im for _, im in load_frames(self.ws, a)], scale=scale, mode=a["art_style"])

    def character_report(self, pid: str, cid: str, required: list[str]) -> dict:
        c = self.ws.get_character(pid, cid)
        return {"masters": check_character_directions(c), "animations": check_animation_set(self.ws, pid, c, required)}

    def assets_local_info(self) -> dict:
        from . import charkit, packs
        p = self.cfg.assets_local_path
        return {
            "assets_local": self.cfg.assets_local,
            "path": str(p),
            "default_path": str(default_assets_local()),
            "exists": p.is_dir(),
            "packs_dir": str(packs.packs_dir(self.cfg)),
            "charkit_dir": str(charkit.base_dir(self.cfg)),
            "packs_override": bool(os.environ.get("ARTSTUDIO_PACKS_DIR", "").strip()),
            "charkit_override": bool(os.environ.get("ARTSTUDIO_CHARKIT_DIR", "").strip()),
            "config_file": str(config_file_path(self.config_path)),
        }

    def set_assets_local(self, raw: str | None) -> dict:
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise StudioError("Invalid assets_local path", code="invalid_path")
        if any(ch in raw for ch in ("\x00", "\r", "\n")):
            raise StudioError("Invalid assets_local path", code="invalid_path")
        cleaned = raw.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
            cleaned = cleaned[1:-1].strip()
        save_config_fields({"assets_local": cleaned}, path=self.config_path)
        self.cfg.assets_local = cleaned
        if "ARTSTUDIO_ASSETS_LOCAL" in os.environ:
            if cleaned:
                os.environ["ARTSTUDIO_ASSETS_LOCAL"] = cleaned
            else:
                os.environ.pop("ARTSTUDIO_ASSETS_LOCAL", None)
        return self.assets_local_info()

    def pick_assets_local_folder(self, initial: str = "") -> dict:
        start = ""
        if isinstance(initial, str) and initial.strip() and not any(ch in initial for ch in ("\x00", "\r", "\n")):
            start = initial.strip()
        else:
            start = str(self.cfg.assets_local_path)
        chosen = pick_directory(start, title="Select local assets folder")
        return {"path": chosen or "", "cancelled": not bool(chosen)}

    def status(self) -> dict:
        return {"workspace": self.ws.summary(), "assets_local": self.assets_local_info(),
                "providers": self.registry.describe(),
                "ffmpeg": importers.video_to_gif_check(self.ffmpeg), "samples": adapters.available(), "time": now()}

    # ------------------------------------------------------------------ job handlers
    def _job_procedural(self, p, ctx, budget, job):
        a = self.procedural(job["project_id"], p["builder"], p.get("params"), p.get("name"), p.get("character_id"), ctx=ctx,
                            edits=p.get("edits"))
        return {"asset_id": a["id"]}

    def _job_replay(self, p, ctx, budget, job):
        a = self.replay_recipe(job["project_id"], Path(p["recipe"]), p.get("name", "replay"), ctx=ctx)
        return {"asset_id": a["id"]}

    def _job_import(self, p, ctx, budget, job):
        p = dict(p)
        path = Path(p.pop("path"))
        extra = [Path(x) for x in p.pop("extra_files", [])] or None
        a = self.import_file(job["project_id"], path, extra_files=extra, **p)
        check_asset(self.ws, a)
        return {"asset_id": a["id"]}

    def _job_import_pack(self, p, ctx, budget, job):
        p = dict(p)
        return self.import_pack(job["project_id"], p.pop("pack"), p.pop("items", None), ctx=ctx, **p)

    def _job_generate(self, p, ctx, budget, job):
        r = self.generate(job["project_id"], ctx=ctx, budget=budget, **p)
        return {"asset_id": r.get("id")} if "id" in r else {"character_id": r["character"]["id"]}

    def _job_regenerate(self, p, ctx, budget, job):
        a = self.regenerate_frame(job["project_id"], ctx=ctx, budget=budget, **p)
        return {"asset_id": a["id"]}

    def _job_export(self, p, ctx, budget, job):
        m = self.export(job["project_id"], **p)
        return {"export_id": m["export_id"], "path": m["path"], "qa": m["qa"]["status"]}

    def _job_action_prompts(self, p, ctx, budget, job):
        ctx.progress(0.05, "building prompts" if p.get("method") == "template" else
                     "writing prompts with Codex" if p.get("method") == "codex" else "writing prompts")
        plan = self.write_action_prompts(job["project_id"], p["character_id"], p.get("method", "template"), p.get("action_ids"),
                                         p.get("language"), ctx=ctx)
        return {"character_id": p["character_id"], "actions": [a["id"] for a in plan["actions"]]}

    def _job_reference_candidates(self, p, ctx, budget, job):
        return self.generate_reference_candidates(job["project_id"], p["character_id"], p["provider_id"], p.get("count", 4),
                                                  p.get("note", ""), p.get("workflow_id"), p.get("params"), ctx=ctx, budget=budget)

    def _job_batch_actions(self, p, ctx, budget, job):
        """p: {"character_id", "action_ids", "provider_id", "workflow_id", "params"} — one strip per action, budgeted."""
        from .jobs import BudgetExceeded
        from .providers.base import Cancelled
        done, failed = [], {}
        ids = p["action_ids"]
        for i, aid in enumerate(ids):
            ctx.check_cancel()
            ctx.progress(i / len(ids), f"action {i + 1}/{len(ids)}: {aid}")
            try:
                a = self.generate_action(job["project_id"], p["character_id"], aid, p["provider_id"], p.get("workflow_id"),
                                         p.get("params"), ctx=ctx, budget=budget)
                done.append(a["id"])
            except (BudgetExceeded, Cancelled):
                raise
            except (GenerationError, StudioError, OSError, ValueError) as e:
                failed[aid] = str(e)
                if len(ids) == 1:
                    raise
        if not done and failed:
            raise GenerationError("All actions failed: " + "; ".join(f"{k}: {v}" for k, v in failed.items())[:1500], "execution_error")
        return {"asset_ids": done, "asset_id": done[-1] if done else None, "failed": failed, "budget_used": budget.used}

    def _job_char3d_run(self, p, ctx, budget, job):
        return self.char3d.run(job["project_id"], p["character_id"], ctx=ctx, budget=budget)

    def _job_batch_generate(self, p, ctx, budget, job):
        """p: {"items": [generate kwargs...]} — stops when the explicit budget is exhausted."""
        results = []
        items = p["items"]
        for i, item in enumerate(items):
            ctx.check_cancel()
            ctx.progress(i / len(items), f"item {i + 1}/{len(items)}")
            r = self.generate(job["project_id"], ctx=ctx, budget=budget, **item)
            results.append(r.get("id"))
        return {"asset_ids": results, "budget_used": budget.used}
