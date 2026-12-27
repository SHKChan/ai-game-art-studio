"""3D character pipeline (artstudio/char3d): graph, state machine, review gates, ops table, runners.

Blender is replaced by tests/fake_blender.py and the Pixal3D ComfyUI call by a stub that returns labelled
fixture files; both are TEST DOUBLES and produce no art. The owner's Python tools (prepare_multiview_inputs,
postprocess_pixel_seq, verify_idle_walk_sync) run for real and need scipy (`pip install -e .[3d]`); without it
those tests FAIL with a clear message instead of being skipped (AGENTS.md: report unavailable, never hide).
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

from helpers import KNIGHT, ROOT, cleanup, mock_comfy, studio, temp_workspace
from PIL import Image, ImageDraw

from artstudio import ops
from artstudio.char3d import graph
from artstudio.char3d.pipeline import Pipeline
from artstudio.char3d.runners import ComfyRunner, StepError, resolve_blender
from artstudio.providers.base import JobContext
from artstudio.util import StudioError

FAKE_BLENDER = f"{sys.executable} {ROOT / 'tests' / 'fake_blender.py'}"
HAS_SCIPY = importlib.util.find_spec("scipy") is not None
SCIPY_MSG = "scipy is required for the 3D pipeline tools: pip install -e .[3d]"


def fourview_sheet(path: Path, n: int = 4) -> Path:
    """Synthetic A-pose four-view sheet on white (geometric test fixture, not artwork)."""
    im = Image.new("RGB", (1600, 900), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for i in range(n):
        x = 120 + i * 380
        d.rounded_rectangle((x + 60, 220, x + 200, 820), radius=30, fill=(110, 60, 150))
        d.ellipse((x + 80, 100, x + 180, 220), fill=(235, 200, 170))
        d.line((x + 60, 300, x, 520), fill=(110, 60, 150), width=24)
        d.line((x + 200, 300, x + 260, 520), fill=(110, 60, 150), width=24)
    im.save(path)
    return path


def weapon_image(path: Path) -> Path:
    im = Image.new("RGB", (600, 600), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.line((300, 40, 300, 560), fill=(150, 110, 50), width=18)
    d.ellipse((260, 20, 340, 100), fill=(60, 90, 220))
    im.save(path)
    return path


class FakeComfy:
    """Stands in for ComfyRunner.run: writes a labelled fixture .glb (no inference happens)."""
    calls = []

    def run(self, prompt, uploads, run_dir, ctx, want_ext=".glb", label="comfy"):
        FakeComfy.calls.append((label, sorted(uploads)))
        f = Path(run_dir) / f"{label}.glb"
        f.write_bytes(b"glTF-fake-test-fixture")
        return {"main": f, "files": [f], "prompt_id": "fake-" + label, "seconds": 0.0, "is_test_fixture": True}

    def free(self):
        pass


class GraphTests(unittest.TestCase):
    def test_graph_and_rework(self):
        nodes = graph.build_graph(["cast"])
        ids = [n["id"] for n in nodes]
        self.assertEqual(ids[:6], ["fourview", "slice", "g1_fourview", "model3d", "build", "g2_model"])
        self.assertIn("anim_idle", ids)  # idle + walk are always part of the set
        self.assertEqual(next(n for n in nodes if n["id"] == "anim_cast")["deps"], ["g2_model", "anim_walk"])
        down = graph.descendants(nodes, "anim_cast")
        self.assertEqual(down, ["g3_cast", "sync", "g4_sprites", "library"])
        self.assertNotIn("g3_walk", down)
        g3 = next(n for n in nodes if n["id"] == "g3_cast")
        self.assertEqual(graph.suggested_rerun(g3, ["silhouette:left"])[0]["node"], "anim_cast")
        with self.assertRaises(StudioError):
            graph.check_reasons("g3", ["silhouette:diagonal"])
        with self.assertRaises(StudioError):
            graph.check_reasons("g1", ["clipping"])
        g4 = next(n for n in nodes if n["id"] == "g4_sprites")
        self.assertEqual(graph.suggested_rerun(g4, ["lost_detail:cast"])[0]["node"], "anim_cast")

    def test_attack_styles(self):
        self.assertEqual(graph.action_spec("attack", "bow", "none")["blender_action"], "Attack_Shot")
        self.assertEqual(graph.action_spec("attack", "staff", "quick_cast")["blender_action"], "Cast_Spell")
        with self.assertRaises(StudioError) as e:
            graph.action_spec("attack", "staff", "staff_strike")
        self.assertEqual(e.exception.code, "not_implemented")


class Char3DTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_workspace()
        cls.s = studio(cls.tmp)
        cls.s.cfg.blender_bin = FAKE_BLENDER
        cls.pid = cls.s.ws.create_project("3D")["id"]
        cls.sheet = fourview_sheet(cls.tmp / "fourview.png")
        cls.weapon = weapon_image(cls.tmp / "staff.png")
        cls.concept = KNIGHT / "idle" / "poster.png"
        import artstudio.char3d.service as svc
        cls._orig = svc.ComfyRunner
        svc.ComfyRunner = lambda cfg, prov: FakeComfy()

    @classmethod
    def tearDownClass(cls):
        import artstudio.char3d.service as svc
        svc.ComfyRunner = cls._orig
        os.environ.pop("FAKE_BLENDER_MODE", None)
        cleanup(cls.tmp)

    def new(self, name, actions=("cast",), **kw):
        return self.s.char3d.create(self.pid, name, self.concept, actions=list(actions), auto_continue=False, **kw)

    def st(self, cid):
        return {n["id"]: n["status"] for n in self.s.char3d.status(self.pid, cid)["nodes"]}

    def human(self, cid, gate, decision="approved", **kw):
        return ops.call(self.s, "char3d_review", {"project": self.pid, "character": cid, "gate": gate,
                                                  "decision": decision, **kw}, human=True)

    def test_full_flow_with_rework(self):
        self.assertTrue(HAS_SCIPY, SCIPY_MSG)
        c3 = self.s.char3d
        cid = self.new("Witch")["character_id"]
        self.assertEqual(c3.status(self.pid, cid)["waiting_for"]["inputs"], ["fourview"])
        c3.submit(self.pid, cid, "fourview", {"sheet": self.sheet, "weapon": self.weapon}, is_test_fixture=True)
        r = c3.run(self.pid, cid)
        self.assertEqual(r["failed"], {}, r)
        self.assertEqual(self.st(cid)["g1_fourview"], "awaiting_review")
        g1 = c3.review_get(self.pid, cid, "g1_fourview")
        self.assertTrue(all(c["ok"] for c in g1["checks"].values()), g1["checks"])
        self.assertTrue((Path(g1["root"]) / g1["outputs"]["check"]).is_file())
        # approvals are human-only
        with self.assertRaises(StudioError) as e:
            ops.call(self.s, "char3d_review", {"project": self.pid, "character": cid, "gate": "g1_fourview",
                                               "decision": "approved"})
        self.assertEqual(e.exception.code, "human_only")
        self.human(cid, "g1_fourview")
        r = c3.run(self.pid, cid)
        self.assertEqual(r["ran"], ["model3d", "build"], r)
        self.assertEqual([x[0] for x in FakeComfy.calls[-2:]], ["body_1024", "weapon_1024"])
        g2 = c3.review_get(self.pid, cid, "g2_model")
        self.assertTrue(g2["is_test_fixture"])
        self.assertTrue(g2["checks"]["qa_check"]["ok"] and g2["checks"]["rig_check"]["ok"])
        self.assertIn("contact_sheet_rest", g2["outputs"])
        self.human(cid, "g2_model")
        r = c3.run(self.pid, cid)
        self.assertEqual(r["failed"], {}, r)
        self.assertEqual(r["ran"][0], "anim_walk")
        st = self.st(cid)
        for a in ("walk", "idle", "cast"):
            self.assertEqual(st[f"g3_{a}"], "awaiting_review")
        cast = c3.review_get(self.pid, cid, "g3_cast")
        self.assertEqual(len(cast["outputs"]["pixel"]["left"]), 12)
        with Image.open(Path(cast["root"]) / cast["outputs"]["pixel"]["left"][0]) as im:
            self.assertEqual(im.size, (64, 64))
        # rework one action: a reason or annotation is mandatory
        with self.assertRaises(StudioError):
            self.human(cid, "g3_cast", "rejected")
        for a in ("walk", "idle"):
            self.human(cid, f"g3_{a}")
        rec = self.human(cid, "g3_cast", "rejected", reasons=["silhouette:left"], note="staff hides the face",
                         annotations=[{"x": 0.4, "y": 0.3, "direction": "left", "frame": 6}])
        self.assertEqual(rec["review"]["suggested_rerun"][0]["node"], "anim_cast")
        q = c3.review_queue(self.pid, "rejected")
        self.assertEqual([x["gate"] for x in q if x["character_id"] == cid], ["g3_cast"])
        rr = c3.rerun(self.pid, cid, "anim_cast", {"pixel_amp": 2.4}, run=False)
        self.assertIn("g3_cast", rr["invalidated"])
        st = self.st(cid)
        self.assertEqual((st["g3_walk"], st["g3_idle"]), ("approved", "approved"))  # untouched actions stay approved
        r = c3.run(self.pid, cid)
        self.assertEqual(r["ran"], ["anim_cast"])
        self.human(cid, "g3_cast")
        r = c3.run(self.pid, cid)
        self.assertEqual(r["ran"], ["sync"], r)
        g4 = c3.review_get(self.pid, cid, "g4_sprites")
        self.assertTrue((Path(g4["root"]) / g4["outputs"]["atlas_meta"]).is_file())
        self.human(cid, "g4_sprites")
        r = c3.run(self.pid, cid)
        self.assertEqual(r["ran"], ["library"])
        ids = c3.status(self.pid, cid)
        assets = [a for a in self.s.ws.list_assets(self.pid, character_id=cid)]
        self.assertEqual(len(assets), 3 * 4)
        self.assertTrue(all(a["provider"]["is_test_fixture"] for a in assets))
        self.assertEqual(ids["waiting_for"], {"inputs": [], "reviews": [], "rejected": [], "failed": [], "running": []})
        self.assertEqual(len(Pipeline(Path(ids["root"])).reviews()), 7)  # g1, g2, 3x g3 + 1 rework, g4

    def test_resubmit_invalidates_everything_downstream(self):
        self.assertTrue(HAS_SCIPY, SCIPY_MSG)
        c3 = self.s.char3d
        cid = self.new("Redo")["character_id"]
        c3.submit(self.pid, cid, "fourview", {"sheet": self.sheet, "weapon": self.weapon})
        c3.run(self.pid, cid)
        self.human(cid, "g1_fourview")
        r = c3.submit(self.pid, cid, "fourview", {"sheet": self.sheet, "weapon": self.weapon})
        self.assertIn("g1_fourview", r["invalidated"])
        self.assertEqual(self.st(cid)["g1_fourview"], "stale")
        c3.run(self.pid, cid)
        self.assertEqual(self.st(cid)["g1_fourview"], "awaiting_review")

    def test_wrong_sheet_and_missing_blender(self):
        self.assertTrue(HAS_SCIPY, SCIPY_MSG)
        c3 = self.s.char3d
        cid = self.new("Broken")["character_id"]
        with self.assertRaises(StudioError):
            c3.submit(self.pid, cid, "fourview", {"sheet": self.sheet})  # weapon image is required
        c3.submit(self.pid, cid, "fourview", {"sheet": self.sheet, "weapon": self.weapon})
        c3.run(self.pid, cid)
        self.human(cid, "g1_fourview")
        old = self.s.cfg.blender_bin
        self.s.cfg.blender_bin = str(self.tmp / "no-such-blender.exe")
        try:
            r = c3.run(self.pid, cid)
        finally:
            self.s.cfg.blender_bin = old
        self.assertEqual(r["failed"]["build"]["code"], "blender_missing")
        self.assertEqual(self.st(cid)["build"], "failed")
        os.environ["FAKE_BLENDER_MODE"] = "fail"
        try:
            c3.rerun(self.pid, cid, "build", run=False)
            r = c3.run(self.pid, cid)
        finally:
            os.environ.pop("FAKE_BLENDER_MODE", None)
        self.assertEqual(r["failed"]["build"]["code"], "step_failed")
        node = next(n for n in c3.status(self.pid, cid)["nodes"] if n["id"] == "build")
        self.assertIn("log_tail", node["error"]["details"])

    def test_profile_and_options(self):
        with self.assertRaises(StudioError):
            self.new("Strike", actions=["attack"], attack_style="staff_strike")
        c = self.new("NoAttack", actions=["attack", "hit"], attack_style="none")
        self.assertNotIn("attack", c["actions"])
        c = self.new("Bow", actions=["attack"], weapon="bow")
        self.assertIn("anim_attack", [n["id"] for n in c["nodes"]])
        r = self.s.char3d.set_profile(self.pid, c["character_id"], {"rig": {"grip_frac": 0.45}})
        self.assertEqual(r["profile"]["rig"]["grip_frac"], 0.45)
        with self.assertRaises(StudioError):
            self.s.char3d.set_profile(self.pid, c["character_id"], {"rig": {"bogus": 1}})

    def test_health(self):
        h = self.s.char3d.health(check_models=False)
        self.assertTrue(h["blender"]["ok"], h)
        self.assertEqual(h["blender"]["version"], "5.3.0")
        self.assertEqual(h["python_tools"]["ok"], HAS_SCIPY)
        os.environ["FAKE_BLENDER_VERSION"] = "4.2.0"
        try:
            self.assertEqual(self.s.char3d.health(check_models=False)["blender"]["code"], "blender_too_old")
        finally:
            os.environ.pop("FAKE_BLENDER_VERSION", None)


class OpsTests(unittest.TestCase):
    def test_table_and_cli(self):
        names = [o["name"] for o in ops.describe()]
        for n in ("char3d_create", "char3d_submit", "char3d_run", "char3d_rerun", "review_queue", "char3d_review"):
            self.assertIn(n, names)
        self.assertTrue(ops.BY_NAME["char3d_review"].human_only)      # agents only after the person allowed it (tests/test_easy.py)
        from artstudio.cli import build_parser
        a = build_parser().parse_args(["char3d", "rerun", "--project", "p", "--character", "c", "--node", "slice",
                                       "--params", '{"slot_order": "front,right,back,left"}'])
        self.assertEqual(a.op_name, "char3d_rerun")
        args = ops.coerce(ops.BY_NAME["char3d_rerun"], {"project": "p", "character": "c", "node": "slice",
                                                         "params": a.op_params})
        self.assertEqual(args["params"]["slot_order"], "front,right,back,left")
        with self.assertRaises(StudioError):
            ops.coerce(ops.BY_NAME["review_queue"], {"status": "maybe"})

    def test_resolve_blender_command_line(self):
        from artstudio.config import Config
        cfg = Config()
        cfg.blender_bin = FAKE_BLENDER
        self.assertEqual(resolve_blender(cfg)[-1], str(ROOT / "tests" / "fake_blender.py"))


class ComfyRunnerTests(unittest.TestCase):
    """The HTTP path (upload -> /prompt -> wait -> /view download) against the mock server (fixtures only)."""

    def test_upload_submit_download(self):
        srv, url = mock_comfy("ok")
        tmp = temp_workspace()
        try:
            s = studio(tmp, url=url)
            prompt = {"1": {"class_type": "LoadImage", "inputs": {"image": "placeholder.png"}},
                      "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "char3d"}}}
            src = weapon_image(tmp / "in.png")
            runner = ComfyRunner(s.cfg, s.registry.get("comfyui"))
            r = runner.run(prompt, {"1": src}, tmp, JobContext(), want_ext=".png", label="t")
            self.assertTrue(r["main"].is_file())
            self.assertTrue(r["is_test_fixture"])
            with self.assertRaises(StepError) as e:
                runner.run(prompt, {"1": src}, tmp, JobContext(), want_ext=".glb", label="t2")
            self.assertEqual(e.exception.code, "no_outputs")
            self.assertIsInstance(runner.missing_models(), list)
        finally:
            srv.shutdown()
            cleanup(tmp)


if __name__ == "__main__":
    unittest.main()
