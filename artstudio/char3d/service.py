"""Char3DService — the 3D character pipeline inside the studio (used by CLI, HTTP and, later, MCP).

The service owns: creating a pipeline for a character, accepting input files (four-view sheet), running the
auto steps until the next gate, recording human reviews, reruns with parameter overrides and the review queue.
Approval is a human decision: the op layer only lets the UI (or the CLI with --i-am-human) call ``review``.
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from PIL import Image

from ..animation import create_animation_asset
from ..providers.base import Cancelled, GenerationError, JobContext
from ..util import StudioError, load_rgba, new_id, now, read_json
from . import imaging
from .graph import (preview_files, ACTIONS, ATTACK_STYLES, DIRECTIONS, GRADES, PALETTE_PROFILES, REASONS, STUDIO_DIRECTION, WEAPONS,
                    action_spec, check_actions, check_reasons, gate_preview_node, suggested_rerun, REWORK, REWORK_HINT)
from .pipeline import Pipeline
from .runners import (GPU_LOCK, BlenderRunner, ComfyRunner, StepError, ToolRunner, blender_health, tools_health)

log = logging.getLogger("artstudio.char3d")
IMAGE_EXT = (".png", ".webp", ".jpg", ".jpeg")
VIEWS = ("front", "left", "back", "right")  # prepare_multiview_inputs slot names
ARMATURE = "ARM_Humanoid"
# assemble_and_rig env defaults (SOP purple-witch values): body / weapon height (m), grip point, hat -> Head bone.
DEFAULT_RIG = {"body_h": 1.21, "weapon_h": 1.10, "grip_frac": 0.50, "head_lock": True}


class Char3DService:
    def __init__(self, studio):
        self.s = studio
        self.ws = studio.ws
        self.cfg = studio.cfg

    # ------------------------------------------------------------------ paths
    def root(self, pid: str, cid: str) -> Path:
        return self.ws.char_dir(pid, cid) / "char3d"

    def pipe(self, pid: str, cid: str) -> Pipeline:
        self.ws.get_character(pid, cid)
        return Pipeline(self.root(pid, cid))

    @staticmethod
    def _rel(root: Path, p: Path) -> str:
        return Path(p).resolve().relative_to(root.resolve()).as_posix()

    def _abs(self, pid: str, cid: str, rel: str) -> Path:
        return self.root(pid, cid) / rel

    # ------------------------------------------------------------------ create / profile
    def create(self, pid: str, name: str, concept: Path, *, actions: list[str] | None = None,
               weapon: str = "staff", attack_style: str = "quick_cast", grade: str = "witch",
               palette_profile: str = "witch", auto_continue: bool = True,
               character_id: str | None = None, description: str = "") -> dict:
        if weapon not in WEAPONS:
            raise StudioError(f"weapon must be one of {list(WEAPONS)}", code="bad_request")
        if attack_style not in ATTACK_STYLES:
            raise StudioError(f"attack_style must be one of {list(ATTACK_STYLES)}", code="bad_request")
        if grade not in GRADES or palette_profile not in PALETTE_PROFILES:
            raise StudioError(f"grade must be one of {list(GRADES)}, palette_profile one of {list(PALETTE_PROFILES)}",
                              code="bad_request")
        acts = check_actions(actions or ACTIONS)
        if weapon == "staff" and attack_style == "none" and "attack" in acts:
            acts.remove("attack")
        if "attack" in acts:
            action_spec("attack", weapon, attack_style)  # refuses styles that are not implemented yet
        if not concept:
            raise StudioError("A concept image is required (palette source for the pixel pass)", code="bad_request")
        self._check_image(concept)
        if character_id:
            c = self.ws.get_character(pid, character_id)
        else:
            c = self.ws.create_character(pid, name, "four", "pixel", description=description)
        cid = c["id"]
        profile = {"name": c["name"], "weapon": weapon, "attack_style": attack_style, "grade": grade,
                   "palette_profile": palette_profile, "rig": dict(DEFAULT_RIG), "region_rules": [], "notes": ""}
        p = Pipeline.create(self.root(pid, cid), pid, cid, acts, profile, auto_continue)
        dst = p.root / "inputs" / ("concept" + Path(concept).suffix.lower())
        shutil.copyfile(concept, dst)
        self.ws.add_character_image(pid, cid, dst, "concept", note="3D pipeline concept")
        return self.status(pid, cid)

    def set_profile(self, pid: str, cid: str, patch: dict) -> dict:
        p = self.pipe(pid, cid)
        allowed = {"weapon", "attack_style", "grade", "palette_profile", "rig", "region_rules", "notes", "name"}
        bad = set(patch) - allowed
        if bad:
            raise StudioError(f"Profile fields not editable: {sorted(bad)}", code="bad_request")
        if "attack_style" in patch and patch["attack_style"] not in ATTACK_STYLES:
            raise StudioError(f"attack_style must be one of {list(ATTACK_STYLES)}", code="bad_request")
        if "weapon" in patch and patch["weapon"] not in WEAPONS:
            raise StudioError(f"weapon must be one of {list(WEAPONS)}", code="bad_request")
        if "grade" in patch and patch["grade"] not in GRADES:
            raise StudioError(f"grade must be one of {list(GRADES)}", code="bad_request")
        if "palette_profile" in patch and patch["palette_profile"] not in PALETTE_PROFILES:
            raise StudioError(f"palette_profile must be one of {list(PALETTE_PROFILES)}", code="bad_request")
        if "rig" in patch and (not isinstance(patch["rig"], dict) or set(patch["rig"]) - set(DEFAULT_RIG)):
            raise StudioError(f"rig keys: {sorted(DEFAULT_RIG)}", code="bad_request")
        with p.lock:
            old = p.profile()
            prof = {**old, **patch}
            p.save_profile(prof)
            data = p.load()
            changed = []
            first = None
            if any(prof.get(k) != old.get(k) for k in ("grade", "rig", "weapon")):
                first = "build"
            elif prof.get("attack_style") != old.get("attack_style") and "anim_attack" in data["nodes"]:
                first = "anim_attack"
            if first and data["nodes"][first]["status"] not in ("pending", "stale"):
                changed = [first, *p.rerun(data, first)]
            p.save(data)
        return {"profile": prof, "invalidated": changed}

    # ------------------------------------------------------------------ status / queue
    def status(self, pid: str, cid: str) -> dict:
        p = self.pipe(pid, cid)
        data = p.load()
        nodes = []
        for n in data["graph"]:
            st = data["nodes"][n["id"]]
            nodes.append({"id": n["id"], "kind": n["kind"], "stage": n["stage"], **({"action": n["action"]} if "action" in n else {}),
                          "status": st["status"], "run_id": st["run_id"], "error": st["error"],
                          "is_test_fixture": st["is_test_fixture"], "updated_at": st["updated_at"]})
        return {"project_id": pid, "character_id": cid, "actions": data["actions"], "auto_continue": data["auto_continue"],
                "profile": p.profile(), "nodes": nodes, "waiting_for": p.blocked_on(data), "root": str(p.root)}

    def characters(self, pid: str | None = None) -> list[tuple[str, str]]:
        projects = [pid] if pid else [x["id"] for x in self.ws.list_projects()]
        out = []
        for p_ in projects:
            for f in sorted((self.ws.project_dir(p_) / "characters").glob("*/char3d/pipeline.json")):
                out.append((p_, f.parent.parent.name))
        return out

    def review_queue(self, pid: str | None = None, status: str = "awaiting_review") -> list[dict]:
        if status not in ("awaiting_review", "rejected", "all"):
            raise StudioError("status must be awaiting_review, rejected or all", code="bad_request")
        out = []
        for p_, cid in self.characters(pid):
            p = Pipeline(self.root(p_, cid))
            data = p.load()
            for n in data["graph"]:
                st = data["nodes"][n["id"]]
                if n["kind"] != "gate" or (st["status"] != status and not (status == "all" and st["status"] in ("awaiting_review", "rejected"))):
                    continue
                src = data["nodes"][gate_preview_node(data["graph"], n["id"])]
                item = {"project_id": p_, "character_id": cid, "gate": n["id"], "stage": n["stage"],
                        "status": st["status"], "since": st["updated_at"], "is_test_fixture": src["is_test_fixture"],
                        "name": self._name(p_, cid), "preview": preview_files(n["stage"], src["outputs"])}
                if "action" in n:
                    item["action"] = n["action"]
                if st["status"] == "rejected":
                    last = (p.reviews(n["id"]) or [{}])[-1]
                    item.update(review=last, suggested_rerun=last.get("suggested_rerun", []))
                out.append(item)
        return sorted(out, key=lambda x: x["since"])

    def _name(self, pid: str, cid: str) -> str:
        try:
            return self.ws.get_character(pid, cid)["name"]
        except StudioError:
            return cid

    def board(self, pid: str) -> list[dict]:
        """Every character of a project that has a 3D pipeline, with node statuses (the UI's board)."""
        out = []
        for p_, cid in self.characters(pid):
            data = Pipeline(self.root(p_, cid)).load()
            nodes = []
            for n in data["graph"]:
                st = data["nodes"][n["id"]]
                item = {"id": n["id"], "kind": n["kind"], "stage": n["stage"], "status": st["status"]}
                if "action" in n:
                    item["action"] = n["action"]
                if n["kind"] == "gate":
                    item["preview"] = preview_files(n["stage"], data["nodes"][gate_preview_node(data["graph"], n["id"])]["outputs"])[:1]
                nodes.append(item)
            out.append({"project_id": p_, "character_id": cid, "name": self._name(p_, cid), "actions": data["actions"],
                        "profile": Pipeline(self.root(p_, cid)).profile(), "nodes": nodes})
        return out

    def review_get(self, pid: str, cid: str, gate: str) -> dict:
        p = self.pipe(pid, cid)
        data = p.load()
        g = p.node_def(data, gate)
        src = gate_preview_node(data["graph"], gate)
        st, sst = data["nodes"][gate], data["nodes"][src]
        return {"gate": gate, "stage": g["stage"], "status": st["status"], "shows": src, "run_id": sst["run_id"],
                "outputs": sst["outputs"], "checks": sst["checks"], "metrics": sst["metrics"],
                "is_test_fixture": sst["is_test_fixture"], "reason_codes": list(REASONS[g["stage"]]),
                "rework": {code: {"node": REWORK[g["stage"]][code].format(action=g.get("action") or "<action>"),
                                  "hint": REWORK_HINT.get(code, "")} for code in REASONS[g["stage"]]},
                "action": g.get("action"), "name": self._name(pid, cid),
                "reviews": p.reviews(gate), "root": str(p.root)}

    # ------------------------------------------------------------------ input / review / rerun
    def submit(self, pid: str, cid: str, node: str, files: dict[str, Path], note: str = "", source: str = "agent",
               is_test_fixture: bool = False) -> dict:
        p = self.pipe(pid, cid)
        if node != "fourview":
            raise StudioError("Only the fourview input accepts files", code="bad_request")
        if "sheet" not in files or "weapon" not in files:
            raise StudioError("fourview needs files.sheet (clean A-pose four-view sheet, Front/Left/Back/Right) and "
                              "files.weapon (standalone weapon image)", code="bad_request")
        unknown = set(files) - {"sheet", "weapon"}
        if unknown:
            raise StudioError(f"Unknown input files: {sorted(unknown)}", code="bad_request")
        for f in files.values():
            self._check_image(f)
        with p.lock:
            data = p.load()
            run_id = p.start(data, node)
            outputs = {}
            for key, f in files.items():
                dst = p.root / "inputs" / f"{node}_{run_id}_{key}{Path(f).suffix.lower()}"
                shutil.copyfile(f, dst)
                outputs[key] = self._rel(p.root, dst)
            p.finish(data, node, outputs, {"source": source, "note": note}, is_test_fixture=is_test_fixture)
            stale = p.invalidate_downstream(data, node)
            p.save(data)
        job = self._continue(pid, cid, data)
        return {"node": node, "run_id": run_id, "outputs": outputs, "invalidated": stale, "job": job}

    def review(self, pid: str, cid: str, gate: str, decision: str, reasons: list[str] | None = None, note: str = "",
               annotations: list[dict] | None = None, by: str | None = None) -> dict:
        from ..jobs import ACTOR
        by = by or ACTOR.get()
        if decision not in ("approved", "rejected"):
            raise StudioError("decision must be approved or rejected", code="bad_request")
        p = self.pipe(pid, cid)
        anns = self._check_annotations(annotations or [])
        with p.lock:
            data = p.load()
            g = p.node_def(data, gate)
            rs = check_reasons(g["stage"], reasons or [])
            if decision == "rejected" and not rs and not anns:
                raise StudioError("A rework needs at least one reason code or one annotation", code="review_reason_required")
            p.review(data, gate, decision)
            src = gate_preview_node(data["graph"], gate)
            rec = {"at": now(), "id": new_id("rev"), "gate": gate, "decision": decision, "reasons": rs, "note": note,
                   "annotations": anns, "by": by, "shows": src, "run_id": data["nodes"][src]["run_id"],
                   "suggested_rerun": suggested_rerun(g, rs) if decision == "rejected" else []}
            p.append_review(rec)
            p.save(data)
        job = self._continue(pid, cid, data) if decision == "approved" else None
        return {"review": rec, "job": job}

    def rerun(self, pid: str, cid: str, node: str, params: dict | None = None, run: bool = True) -> dict:
        p = self.pipe(pid, cid)
        with p.lock:
            data = p.load()
            stale = p.rerun(data, node, params)
            p.save(data)
        job = self._continue(pid, cid, data, force=True) if run else None
        return {"node": node, "params": data["nodes"][node]["params"], "invalidated": stale, "job": job}

    def _continue(self, pid: str, cid: str, data: dict, force: bool = False) -> dict | None:
        """Auto-continue: queue a run job when deterministic steps are ready."""
        if not (data.get("auto_continue") or force):
            return None
        p = Pipeline(self.root(pid, cid))
        if not p.runnable(data) and not [n for n in data["graph"] if n["kind"] == "gate" and
                                        data["nodes"][n["id"]]["status"] in ("pending", "stale") and p.deps_done(data, n)]:
            return None
        from ..jobs import ACTOR
        tok = ACTOR.set("studio")
        try:
            job = self.s.jobs.submit("char3d_run", {"character_id": cid}, project_id=pid, label=f"3D pipeline {cid}")
        finally:
            ACTOR.reset(tok)
        return {"id": job["id"], "kind": job["kind"]}

    @staticmethod
    def _check_image(path: Path) -> None:
        path = Path(path)
        if not path.is_file():
            raise StudioError(f"File not found: {path}")
        if path.suffix.lower() not in IMAGE_EXT:
            raise StudioError(f"Unsupported file type {path.suffix}")
        with Image.open(path) as im:
            im.verify()

    @staticmethod
    def _check_annotations(anns: list) -> list[dict]:
        out = []
        for a in anns:
            if not isinstance(a, dict):
                raise StudioError("annotations must be objects", code="bad_request")
            rec = {}
            for k in ("x", "y"):
                if k in a:
                    rec[k] = float(a[k])
            if "frame" in a:
                rec["frame"] = int(a["frame"])
            if "direction" in a:
                if a["direction"] not in DIRECTIONS:
                    raise StudioError(f"annotation direction must be one of {list(DIRECTIONS)}", code="bad_request")
                rec["direction"] = a["direction"]
            if a.get("image"):
                rec["image"] = str(a["image"])[:200]
            if a.get("note"):
                rec["note"] = str(a["note"])[:500]
            if not rec:
                raise StudioError("empty annotation", code="bad_request")
            out.append(rec)
        return out

    # ------------------------------------------------------------------ running
    def run(self, pid: str, cid: str, ctx: JobContext | None = None, budget=None, max_steps: int = 50) -> dict:
        """Run auto steps until every branch waits for an input, a review, or has failed."""
        ctx = ctx or JobContext()
        p = self.pipe(pid, cid)
        ran, failed = [], {}
        for _ in range(max_steps):
            ctx.check_cancel()
            with p.lock:
                data = p.load()
                p.open_gates(data)
                todo = p.runnable(data)
                if not todo:
                    p.save(data)
                    break
                nid = todo[0]
                ctx.state["char3d_frac"] = round(sum(1 for x in data["nodes"].values() if x["status"] in ("done", "approved"))
                                                 / max(1, len(data["nodes"])), 3)
                run_id = p.start(data, nid)
                p.save(data)
            n = p.node_def(data, nid)
            run_dir = p.root / "runs" / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            _progress(ctx, f"{nid}: running")
            try:
                res = self._step(p, data, n, run_dir, ctx, budget)
            except Cancelled:
                with p.lock:
                    d2 = p.load()
                    p.fail(d2, nid, "cancelled", "Cancelled by user")
                    p.save(d2)
                raise
            except (StepError, StudioError, GenerationError, OSError, ValueError) as e:
                code = getattr(e, "code", None) or "error"
                details = getattr(e, "params", None) or getattr(e, "details", None) or None
                log.warning("char3d step failed node=%s code=%s err=%s", nid, code, e)
                with p.lock:
                    d2 = p.load()
                    p.fail(d2, nid, code, str(e), details)
                    p.save(d2)
                failed[nid] = {"code": code, "message": str(e)}
                continue
            with p.lock:
                d2 = p.load()
                fx = res.get("is_test_fixture", False) or any(d2["nodes"][d]["is_test_fixture"] for d in n["deps"])
                p.finish(d2, nid, res["outputs"], res.get("metrics"), res.get("checks"), is_test_fixture=fx)
                p.open_gates(d2)
                p.save(d2)
            ran.append(nid)
        st = self.status(pid, cid)
        return {"ran": ran, "failed": failed, "waiting_for": st["waiting_for"]}

    def _step(self, p: Pipeline, data: dict, n: dict, run_dir: Path, ctx, budget) -> dict:
        nid = n["id"]
        params = data["nodes"][nid]["params"]
        if nid == "slice":
            return self._step_slice(p, data, run_dir, params, ctx)
        if nid == "model3d":
            return self._step_model3d(p, data, run_dir, params, ctx, budget)
        if nid == "build":
            return self._step_build(p, data, run_dir, params, ctx)
        if nid.startswith("anim_"):
            return self._step_anim(p, data, n["action"], run_dir, params, ctx)
        if nid == "sync":
            return self._step_sync(p, data, run_dir, params, ctx)
        if nid == "library":
            return self._step_library(p, data)
        raise StudioError(f"No runner for node {nid}")

    def _files(self, root: Path, base: Path, pattern: str) -> list[str]:
        return [self._rel(root, f) for f in sorted(base.glob(pattern))]

    def _concept(self, p: Pipeline) -> Path:
        c = next(iter(sorted((p.root / "inputs").glob("concept.*"))), None)
        if not c:
            raise StepError("The concept image is missing (char3d create --concept)", code="bad_request")
        return c

    # ---------- G1: slice (prepare_multiview_inputs.py)
    def _step_slice(self, p, data, run_dir, params, ctx) -> dict:
        src = data["nodes"]["fourview"]["outputs"]
        order = params.get("slot_order") or "front,left,back,right"
        if isinstance(order, list):
            order = ",".join(order)
        args = ["--src-4view", p.root / src["sheet"], "--src-staff", p.root / src["weapon"], "--out-dir", run_dir,
                "--comfy-input", "", "--prefix", "mv", "--slot-order", order]
        if params.get("flip_left"):
            args.append("--flip-left")
        secs = ToolRunner(self.cfg).run("prepare_multiview_inputs", args, run_dir, ctx)
        views = {v: run_dir / f"mv_{v}.png" for v in VIEWS}
        missing = [v for v, f in views.items() if not f.is_file()]
        if missing or not (run_dir / "mv_staff.png").is_file():
            raise StepError(f"prepare_multiview_inputs wrote no slices for {missing or ['staff']}", code="bad_result")
        checks = imaging.fourview_checks({v: load_rgba(f) for v, f in views.items()})
        outputs = {"views": {v: self._rel(p.root, f) for v, f in views.items()},
                   "weapon": self._rel(p.root, run_dir / "mv_staff.png"),
                   "check": self._rel(p.root, run_dir / "sliced_4views_check.png"),
                   "sheet": src["sheet"], "weapon_src": src["weapon"], "concept": self._rel(p.root, self._concept(p))}
        return {"outputs": outputs, "checks": checks, "metrics": {"slot_order": order, "seconds": secs}}

    # ---------- G2: model3d (ComfyUI Pixal3D) and build (stylize_npr_pipeline.py + QA)
    def _comfy_with_fallback(self, runner, builder, uploads, run_dir, ctx, budget, label, params) -> dict:
        last = None
        tries = [True, False] if params.get("upsample_1024", True) else [False]
        for up in tries:
            if budget is not None:
                budget.spend(1)
            try:
                return runner.run(builder(prefix="mv", use_upsample_1024=up), uploads, run_dir, ctx, ".glb",
                                  f"{label}_{1024 if up else 512}")
            except StepError as e:
                if e.code not in ("execution_error", "no_outputs"):
                    raise
                last = e
                log.warning("comfy %s failed (%s); %s", label, e.code, "trying 512 fallback" if up else "giving up")
                runner.free()
        raise last

    def _step_model3d(self, p, data, run_dir, params, ctx, budget) -> dict:
        from . import comfy_prompts as cp
        sl = data["nodes"]["slice"]["outputs"]
        runner = ComfyRunner(self.cfg, self.s.registry.get("comfyui"))
        _progress(ctx, "model3d: waiting for GPU")
        with GPU_LOCK:
            body = self._comfy_with_fallback(runner, cp.build_multiview_body_prompt,
                                             {cp.BODY_LOAD_NODES[v]: p.root / sl["views"][v] for v in VIEWS},
                                             run_dir, ctx, budget, "body", params)
            runner.free()
            weapon = self._comfy_with_fallback(runner, cp.build_staff_prompt, {cp.WEAPON_LOAD_NODE: p.root / sl["weapon"]},
                                               run_dir, ctx, budget, "weapon", params)
            runner.free()
        raw = run_dir / "raw"
        raw.mkdir(exist_ok=True)
        shutil.copyfile(body["main"], raw / "mage_body_raw.glb")
        shutil.copyfile(weapon["main"], raw / "mage_staff_raw.glb")
        return {"outputs": {"body": self._rel(p.root, raw / "mage_body_raw.glb"),
                            "weapon": self._rel(p.root, raw / "mage_staff_raw.glb")},
                "metrics": {"body_seconds": body["seconds"], "weapon_seconds": weapon["seconds"],
                            "prompt_ids": [body["prompt_id"], weapon["prompt_id"]], "server": self.cfg.comfyui.url},
                "is_test_fixture": body["is_test_fixture"] or weapon["is_test_fixture"]}

    def _asset_name(self, data: dict) -> str:
        return re.sub(r"[^A-Za-z0-9]+", "_", data["character_id"]).strip("_") or "character"

    def _step_build(self, p, data, run_dir, params, ctx) -> dict:
        prof = p.profile()
        rig = {**DEFAULT_RIG, **(prof.get("rig") or {}), **{k: v for k, v in params.items() if k in DEFAULT_RIG}}
        asset = run_dir / "asset"
        for sub in ("raw", "concept", "outputs", "renders"):
            (asset / sub).mkdir(parents=True, exist_ok=True)
        m = data["nodes"]["model3d"]["outputs"]
        shutil.copyfile(p.root / m["body"], asset / "raw" / "mage_body_raw.glb")
        shutil.copyfile(p.root / m["weapon"], asset / "raw" / "mage_staff_raw.glb")
        concept = self._concept(p)
        with Image.open(concept) as im:
            im.convert("RGBA").save(asset / "concept" / "concept_original.png")
        name = self._asset_name(data)
        env = {"ART3D_ASSET_DIR": asset, "ART3D_NAME": name, "ART3D_ARMATURE_NAME": ARMATURE,
               "ART3D_BODY_H": rig["body_h"], "ART3D_STAFF_H": rig["weapon_h"], "ART3D_STAFF_GRIP_FRAC": rig["grip_frac"],
               "ART3D_HEAD_LOCK": "1" if rig["head_lock"] else "0", "ART3D_GRADE": params.get("grade") or prof.get("grade", "witch"),
               "ART3D_WEAPON_STYLE": prof.get("weapon", "staff")}
        runner = BlenderRunner(self.cfg)
        _progress(ctx, "build: waiting for GPU")
        with GPU_LOCK:
            secs = runner.run("stylize_npr_pipeline", [], run_dir, ctx, env=env)
        blend = asset / "outputs" / f"{name}_npr_rigged.blend"
        glb = asset / "outputs" / f"{name}_npr_rigged.glb"
        if not blend.is_file() or not glb.is_file():
            raise StepError("stylize_npr_pipeline did not write the rigged .blend / .glb", code="bad_result")
        checks = {}
        qa_json, rig_json = run_dir / "qa_check.json", run_dir / "rig_check.json"
        runner.run("studio_qa", ["--mode", "qa", "--glb", glb, "--objects", "Mage_Body", "Mage_Staff", "--result", qa_json],
                   run_dir, ctx, log_name="qa_check")
        runner.run("studio_qa", ["--mode", "rig", "--armature", ARMATURE, "--profile", "unity", "--result", rig_json],
                   run_dir, ctx, blend=blend, log_name="rig_check")
        for key, f in (("qa_check", qa_json), ("rig_check", rig_json)):
            res = read_json(f) if f.is_file() else {"ok": False, "error": "no result"}
            checks[key] = {"ok": bool(res.get("ok")), "value": res.get("report", res.get("error"))}
        renders = asset / "renders"
        outputs = {"blend": self._rel(p.root, blend), "glb": self._rel(p.root, glb),
                   "renders": self._files(p.root, renders, "*.png"), "gifs": self._files(p.root, renders, "*.gif")}
        for key in ("contact_sheet_rest", "detail_check", "compare_local", "idle_strip"):
            if (renders / f"{key}.png").is_file():
                outputs[key] = self._rel(p.root, renders / f"{key}.png")
        return {"outputs": outputs, "checks": checks, "metrics": {"seconds": secs, "rig": rig, "env": {
            k: str(v) for k, v in env.items() if k != "ART3D_ASSET_DIR"}}}

    # ---------- G3: one action (export_sprite_sequence.py + postprocess_pixel_seq.py)
    def _step_anim(self, p, data, action, run_dir, params, ctx) -> dict:
        prof = p.profile()
        spec = {**action_spec(action, prof.get("weapon", "staff"), prof.get("attack_style", "quick_cast")),
                **{k: v for k, v in params.items() if k in ("frames", "fps", "cycle_frames", "pixel_amp", "compare_frame")}}
        blend = p.root / data["nodes"]["build"]["outputs"]["blend"]
        out, tmp = run_dir / "renders", run_dir / "tmp"
        out.mkdir(exist_ok=True)
        args = []
        if spec.get("blender_action"):
            args += ["--action", spec["blender_action"], "--cycle-frames", spec["cycle_frames"]]
        args += ["--frames", spec["frames"], "--weapon-style", prof.get("weapon", "staff"),
                 "--hd-size", params.get("hd_size", self.cfg.char3d.hd_size),
                 "--pixel-size", params.get("pixel_size", self.cfg.char3d.pixel_canvas),
                 "--directions", *DIRECTIONS, "--out-dir", out, "--tmp-dir", tmp]
        if spec.get("pixel_amp") is not None:
            args += ["--pixel-amp", spec["pixel_amp"]]
        if action != "walk":
            args += ["--framing-from", p.root / data["nodes"]["anim_walk"]["outputs"]["sprite_meta"]]
        _progress(ctx, f"{action}: waiting for GPU")
        with GPU_LOCK:
            secs = BlenderRunner(self.cfg).run("export_sprite_sequence", args, run_dir, ctx, blend=blend)
        meta = tmp / "sprite_meta.json"
        if not meta.is_file():
            raise StepError("export_sprite_sequence wrote no sprite_meta.json", code="bad_result")
        pp = ["--out-dir", out, "--tmp-dir", tmp, "--concept", self._concept(p), "--prefix", action,
              "--frames", spec["frames"], "--fps", spec["fps"], "--compare-frame", spec["compare_frame"],
              "--palette-profile", params.get("palette_profile") or prof.get("palette_profile", "witch")]
        secs2 = ToolRunner(self.cfg).run("postprocess_pixel_seq", pp, run_dir, ctx)
        outputs = {"sprite_meta": self._rel(p.root, meta), "fps": int(spec["fps"]), "loop": bool(spec["loop"]),
                   "blender_action": spec.get("blender_action"), "hd": {}, "pixel": {}}
        for d in DIRECTIONS:
            outputs["hd"][d] = self._files(p.root, out / f"{action}_seq_hd" / d, f"{action}_{d}_*.png")
            outputs["pixel"][d] = self._files(p.root, out / f"{action}_seq_pixel" / d, f"{action}_{d}_*.png")
            if len(outputs["pixel"][d]) != int(spec["frames"]):
                raise StepError(f"{action}/{d}: expected {spec['frames']} pixel frames, got {len(outputs['pixel'][d])}",
                                code="bad_result")
        for key, rel in (("hd_gif", f"{action}_hd_4dir.gif"), ("pixel_gif", f"{action}_pixel_4dir_x2.gif"),
                         ("compare", f"{action}_4dir_compare.png"),
                         ("hd_sheet", f"{action}_seq_hd/{action}_hd_4dir_sheet.png"),
                         ("pixel_sheet", f"{action}_seq_pixel/{action}_px_4dir_sheet_x2.png"),
                         ("palette", f"{action}_seq_pixel/palette_swatch.png")):
            if (out / rel).is_file():
                outputs[key] = self._rel(p.root, out / rel)
        return {"outputs": outputs, "metrics": {"seconds": secs + secs2, "spec": spec, "sprite_meta": read_json(meta)}}

    # ---------- G4: sync (verify_idle_walk_sync.py) and library import
    def _step_sync(self, p, data, run_dir, params, ctx) -> dict:
        renders = run_dir / "renders"
        renders.mkdir(exist_ok=True)
        extra, metas = [], []
        for a in data["actions"]:
            node = data["nodes"][f"anim_{a}"]
            src = (p.root / node["outputs"]["pixel"]["down"][0]).parent.parent
            shutil.copytree(src, renders / src.name, dirs_exist_ok=True)
            if a not in ("idle", "walk"):
                frames = len(node["outputs"]["pixel"]["down"])
                extra.append(f"{a}:{node['outputs']['fps']}:{'true' if node['outputs'].get('loop') else 'false'}:{frames}")
                metas.append(f"{a}:{p.root / node['outputs']['sprite_meta']}")
        walk = data["nodes"]["anim_walk"]["outputs"]
        args = ["--renders-dir", renders, "--walk-meta", p.root / walk["sprite_meta"], "--directions", *DIRECTIONS,
                "--frames", len(walk["pixel"]["down"]), "--extra-actions", *extra]
        if metas:
            args += ["--action-metas", *metas]
        secs = ToolRunner(self.cfg).run("verify_idle_walk_sync", args, run_dir, ctx)
        atlas = renders / "sprite_atlas_meta.json"
        if not atlas.is_file():
            raise StepError("verify_idle_walk_sync wrote no sprite_atlas_meta.json", code="bad_result")
        outputs = {"atlas_meta": self._rel(p.root, atlas)}
        for key in ("idle_walk_transition_check.png", "idle_to_walk_4dir_x2.gif", "all_actions_sync_check.png",
                    "all_actions_4dir_x2.gif"):
            if (renders / key).is_file():
                outputs[key.rsplit(".", 1)[0]] = self._rel(p.root, renders / key)
        return {"outputs": outputs, "checks": {"atlas_meta": {"ok": True}}, "metrics": {"seconds": secs}}

    def _step_library(self, p, data) -> dict:
        pid, cid = data["project_id"], data["character_id"]
        c = self.ws.get_character(pid, cid)
        fx = any(data["nodes"][f"anim_{a}"]["is_test_fixture"] for a in data["actions"])
        provider = {"id": "char3d", "kind": "pipeline", "is_test_fixture": fx,
                    **({"warning": "TEST FIXTURE from fake Blender / mock ComfyUI - not artwork."} if fx else {})}
        ids = []
        for a in data["actions"]:
            node = data["nodes"][f"anim_{a}"]
            dur = int(1000 / max(1, int(node["outputs"]["fps"])))
            for d in DIRECTIONS:
                frames = [(load_rgba(p.root / f), dur) for f in node["outputs"]["pixel"][d]]
                asset = create_animation_asset(self.ws, pid, f"{c['name']} {a} {d}", frames, anim_name=a,
                                               direction=STUDIO_DIRECTION[d], mode="pixel", provider=provider,
                                               character_id=cid, origin="generated", loop=bool(node["outputs"].get("loop")),
                                               tags=["character", "char3d", a],
                                               processing_note={"char3d": {"run_id": node["run_id"],
                                                                           "blender_action": node["outputs"].get("blender_action")}})
                ids.append(asset["id"])
        return {"outputs": {"asset_ids": ids}, "metrics": {"assets": len(ids)}}

    # ------------------------------------------------------------------ health
    def health(self, check_models: bool = True) -> dict:
        prov = self.s.registry.get("comfyui")
        st = prov.status()
        comfy = {"ok": st.available, "url": self.cfg.comfyui.url, "reason": st.reason,
                 "is_mock": bool(st.details.get("is_mock"))}
        if st.available and check_models:
            missing = ComfyRunner(self.cfg, prov).missing_models()
            comfy["missing_models"] = missing
            comfy["ok"] = missing == [] or missing is None
        out = {"blender": blender_health(self.cfg), "python_tools": tools_health(self.cfg), "comfyui": comfy,
               "gpu_lock": {"busy": GPU_LOCK.locked()}}
        out["ready"] = all(out[k]["ok"] for k in ("blender", "python_tools", "comfyui"))
        return out


def _progress(ctx, msg: str) -> None:
    ctx.progress(ctx.state.get("char3d_frac", 0.0), msg)
