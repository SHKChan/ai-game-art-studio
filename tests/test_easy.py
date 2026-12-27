"""Easy AI page, skill composer, live view, agent rights and the completeness of the agent operations."""
import json
import struct
import sys
import threading
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import test_workbench  # noqa: E402
from helpers import mock_comfy  # noqa: E402

from artstudio import easy, easy_words, ops, ops_studio, skill  # noqa: E402
from artstudio.jobs import ACTOR  # noqa: E402
from artstudio.util import StudioError  # noqa: E402

Base = test_workbench.Base


def picture(size=512, bg=(196, 198, 202), gradient=True):
    """A red potion-like shape on a slightly uneven background, as image models paint it."""
    yy, xx = np.mgrid[0:size, 0:size] / size
    a = np.array(bg)[None, None] + (xx[..., None] * 24 - yy[..., None] * 18 if gradient else 0)
    a = a + np.random.default_rng(3).normal(0, 1.5, (size, size, 1))
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(im)
    d.ellipse([size * .3, size * .4, size * .7, size * .85], fill=(190, 30, 40, 255), outline=(40, 10, 20, 255), width=6)
    d.rectangle([size * .44, size * .2, size * .56, size * .42], fill=(120, 80, 40, 255), outline=(40, 20, 10, 255), width=5)
    return im.filter(ImageFilter.GaussianBlur(.7))


class WordTests(unittest.TestCase):
    def test_chinese_becomes_ordered_english(self):
        t = easy_words.translate
        self.assertEqual(t("燃烧的红色长剑，剑柄镶着蓝宝石"), ("burning red longsword, sword hilt inlaid with sapphire", []))
        self.assertEqual(t("戴着紫色大帽子的年轻女巫")[0], "young witch wearing purple big hat")
        self.assertEqual(t("戴着红色的帽子的女巫")[0], "witch wearing red hat")
        self.assertEqual(t("一把饕餮纹的青铜古剑"), ("bronze ancient sword", ["饕餮纹"]))
        self.assertEqual(t("a red sword"), ("a red sword", []))
        self.assertEqual(t("  "), ("", []))

    def test_every_idea_on_the_page_is_understood(self):
        for k in easy_words.KINDS:
            for _, zh in k["ideas"]:
                en, unknown = easy_words.translate(zh)
                self.assertFalse(unknown, zh)
                self.assertFalse(easy_words.has_chinese(en))

    def test_prompts(self):
        for k in easy_words.KIND:
            for s in easy_words.STYLE:
                pos, neg = easy_words.prompt(k, s, "a sword.", sd=True)
                self.assertNotIn("{x}", pos + neg)
                self.assertNotIn("a single a ", pos)


class PictureTests(unittest.TestCase):
    def test_cut_out_uneven_background(self):
        out, state = easy.cut_out(picture())
        a = np.asarray(out)[..., 3]
        self.assertEqual(state, "clean")
        self.assertEqual(a[:60].max(), 0)
        self.assertEqual(a[300, 256], 255)
        self.assertLess(abs((a > 127).mean() - .16), .03)

    def test_busy_background_is_reported(self):
        im = Image.fromarray(np.random.default_rng(1).integers(0, 255, (256, 256, 3), np.uint8)).convert("RGBA")
        out, state = easy.cut_out(im)
        self.assertEqual(state, "failed")
        self.assertEqual(out.tobytes(), im.tobytes())

    def test_pixels_are_hard_and_few(self):
        p = easy.to_pixels(easy.cut_out(picture())[0], 48, 12)
        a = np.asarray(p)
        self.assertEqual(p.height, 48)
        self.assertEqual(set(np.unique(a[..., 3])), {0, 255})
        self.assertLessEqual(len(np.unique(a[a[..., 3] > 0][:, :3], axis=0)), 12)

    def test_settings_fit_the_model(self):
        L = {"samplers": ["dpmpp_2m"], "schedulers": ["karras"]}
        a = easy.tune("sd_xl_base_1.0.safetensors", "normal", "square", L)
        b = easy.tune("v1-5-pruned.safetensors", "normal", "tall", L)
        c = easy.tune("dreamshaperXL_lightning.safetensors", "normal", "square", L)
        self.assertEqual((a["width"], a["steps"], a["scheduler"]), (1024, 24, "karras"))
        self.assertEqual((b["width"], b["height"], b["cfg"]), (384, 640, 7.0))
        self.assertEqual((c["steps"], c["cfg"]), (6, 1.8))
        self.assertEqual(easy.tune("flux1-dev.safetensors", "quick", "square", L)["cfg"], 1.0)
        self.assertEqual(easy.tune("custom.safetensors", "quick", "square", L, 6.5)["width"], 1024)       # by file size

    def test_errors_are_explained(self):
        e = easy.explain
        self.assertEqual(e("execution_error", "ComfyUI execution failed", {"messages": [["execution_error", {"exception_message": "Allocation on device 0 would exceed"}]]})["fixes"], ["smaller", "lowvram"])
        self.assertEqual(e("provider_unavailable", "x")["fixes"], ["start", "setup"])
        self.assertIn("mirror", e("download_failed", "huggingface.co could not be reached")["fixes"])
        self.assertNotIn("mirror", e("download_failed", "github.com: reset")["fixes"])
        self.assertEqual(e("whatever", "?")["fixes"], ["retry", "log"])
        for _, _, r in easy.RULES:
            self.assertTrue(r["title_zh"] and r["text_zh"])


class EasyFlow(Base):
    def setUp(self):
        super().setUp()
        self.srv, url = mock_comfy()
        self.s.cfg.comfyui.url = url
        self.s.reload_providers()

    def tearDown(self):
        self.srv.shutdown()
        super().tearDown()

    def draw(self, **kw):
        return self.s.jobs.wait(self.s.easy_submit(self.pid, {"text": "燃烧的长剑", **kw})["id"], timeout=60)

    def test_draw_change_keep(self):
        j = self.draw(kind="item", style="pixel", quality="quick", count=2)
        self.assertEqual(j["status"], "succeeded", j.get("error"))
        self.assertEqual(j["budget_used"], 2)
        pics = self.s.easy_list(self.pid)["pictures"]
        self.assertEqual([p["id"] for p in pics][::-1], j["result"]["pictures"])
        p = pics[0]
        self.assertIn("burning longsword", p["prompt"])
        self.assertTrue(p["is_test_fixture"])
        self.assertNotEqual(pics[0]["seed"], pics[1]["seed"])
        self.assertEqual(p["params"]["steps"], 14)
        c = self.draw(base=p["id"], change="little", text="燃烧的蓝色长剑")
        self.assertEqual(c["status"], "succeeded", c.get("error"))
        n = self.s.easy_list(self.pid)["pictures"][0]
        self.assertEqual((n["base"], n["params"]["denoise"], n["kind"]), (p["id"], .35, "item"))
        r = self.s.easy_preview(self.pid, p["id"], size=48)
        self.assertEqual(r["size"][1], 48)
        a = self.s.easy_keep(self.pid, p["id"], "Sword", size=48)
        self.assertEqual((a["name"], a["type"], a["art_style"], a["provider"]["is_test_fixture"]), ("Sword", "item", "pixel", True))
        self.assertIn(a["id"], self.s.easy_list(self.pid)["pictures"][1]["kept"] + self.s.easy_list(self.pid)["pictures"][2]["kept"])
        ch = self.s.easy_character(self.pid, p["id"], "Hero")
        self.assertTrue(self.s.ws.get_character(self.pid, ch["character_id"])["masters"])
        self.s.easy_delete(self.pid, [p["id"]])
        with self.assertRaises(StudioError):
            self.s.easy_picture(self.pid, p["id"])

    def test_live_view_has_steps_and_picture(self):
        self.srv.shutdown()
        from server import serve
        self.srv = serve(0, None, "ok", step_delay=.05)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.s.cfg.comfyui.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.s.reload_providers()
        j = self.s.easy_submit(self.pid, {"text": "a sword", "count": 1})
        seen, end = None, time.time() + 20
        while time.time() < end and not seen:
            for r in self.s.monitor.status()["running"]:
                if r.get("step", 0) > 4 and r["preview"]:
                    seen = r, self.s.monitor.preview(j["id"])
            time.sleep(.02)
        self.s.jobs.wait(j["id"], timeout=60)
        self.assertTrue(seen)
        r, (data, mime) = seen
        self.assertEqual((r["steps"], r["phase"], mime), (24, "Drawing", "image/jpeg"))
        self.assertGreater(r["per_step"], .02)
        self.assertGreater(r["left"], 0)
        self.assertEqual(data[:2], b"\xff\xd8")
        self.assertIsNone(self.s.monitor.preview(j["id"]))
        self.assertNotIn("preview", json.dumps(self.s.jobs.get(j["id"])["state"]))

    def test_no_text_and_unknown_words(self):
        with self.assertRaises(StudioError):
            self.s.easy_submit(self.pid, {"text": " "})
        self.s.registry.get("codex").status = lambda: type("S", (), {"available": False, "reason": "", "details": {}})()
        j = self.draw(text="饕餮")
        self.assertEqual(j["error_code"], "no_description")

    def test_out_of_memory_is_explained(self):
        self.srv.shutdown()
        self.srv, self.s.cfg.comfyui.url = mock_comfy("fail")
        self.s.reload_providers()
        j = self.draw()
        self.assertEqual(j["status"], "failed")
        self.assertIn("lowvram", easy.explain(j["error_code"], j["error"], j["error_details"])["fixes"])

    def test_agent_waits_when_asked(self):
        self.s.flow.update({"hold": "agent"})
        t = ACTOR.set("agent")
        try:
            r = ops.call(self.s, "draw", {"project": self.pid, "text": "a sword"})
        finally:
            ACTOR.reset(t)
        self.assertEqual(r["status"], "held")


class SetupTests(Base):
    def test_one_button_prepares_everything_and_connects(self):
        e, calls = self.s.envs, []
        srv, url = mock_comfy()
        self.addCleanup(srv.shutdown)
        d = e.root / "ComfyUI"

        def install(p, ctx):
            calls.append(p["component"])
            (d / "models").mkdir(parents=True, exist_ok=True)
            (d / "main.py").write_text("", encoding="utf-8")
            (d / "comfy").mkdir(exist_ok=True)
            (d / "nodes.py").write_text("", encoding="utf-8")
            e._remember(comfyui_dir=str(d))

        def model(p, ctx):
            calls.append(p["file"])
            f = d / "models" / p["folder"] / p["file"]
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x")

        def start(wait=0, ctx=None):
            calls.append("start")
            self.s.cfg.comfyui.url = url
            self.s.reload_providers()
        self.s.cfg.comfyui.url = "http://127.0.0.1:9"
        self.s.reload_providers()
        e.job_install, e.job_model, e.start = install, model, start
        st = self.s.easy_status()
        self.assertEqual((st["painters"][0]["need"], st["kit"]["pick"], st["kit"]["slow"]), ("install", "light", True))
        j = self.s.jobs.wait(self.s.easy_setup(["draw"])["id"], timeout=30)
        self.assertEqual(j["status"], "succeeded", j.get("error"))
        self.assertEqual(calls[:2], ["comfyui", "start"])
        self.assertTrue(calls[2].endswith(".safetensors"))
        self.assertEqual(j["state"]["done"], j["state"]["steps"])
        self.assertTrue(self.s.flow.load()["routes"]["reference"].startswith("profile:"))
        calls.clear()
        self.s.jobs.wait(self.s.easy_setup(["draw"])["id"], timeout=30)
        self.assertEqual(calls, ["start"])          # nothing twice
        with self.assertRaises(StudioError):
            self.s.easy_setup([])

    def test_token_is_not_sent_to_a_mirror(self):
        from artstudio import secrets
        from artstudio.envs import service
        secrets.set_secret("hf_token", "hf_secret_value")
        seen = []
        real, service.fetch = service.fetch, lambda *a, **k: seen.append((a, k))
        try:
            (self.s.envs.root / "ComfyUI" / "models").mkdir(parents=True)
            (self.s.envs.root / "ComfyUI" / "main.py").write_text("", encoding="utf-8")
            (self.s.envs.root / "ComfyUI" / "comfy").mkdir()
            (self.s.envs.root / "ComfyUI" / "nodes.py").write_text("", encoding="utf-8")
            self.s.envs._remember(comfyui_dir=str(self.s.envs.root / "ComfyUI"))
            self.s.envs.c.hf_endpoint = "https://hf-mirror.com"
            from artstudio.providers.base import JobContext
            for host in ("hf-mirror.com", "huggingface.co"):
                self.s.envs.job_model({"url": f"https://{host}/a/b.safetensors", "folder": "checkpoints", "file": "b.safetensors"}, JobContext())
        finally:
            service.fetch = real
        self.assertNotIn("hf_secret_value", repr(seen[0]))
        self.assertIn("hf_secret_value", repr(seen[1]))


class ShapeTests(Base):
    def test_glb(self):
        from artstudio.mesh3d import to_glb
        out = self.tmp / "m.obj"
        old, sys.argv = sys.argv, ["x", "--out", str(out)]
        try:
            exec(compile((Path(__file__).parent / "fake_triposr.py").read_text(encoding="utf-8"), "f", "exec"), {})
        finally:
            sys.argv = old
        b = to_glb(out)
        magic, ver, size = struct.unpack("<III", b[:12])
        self.assertEqual((magic, ver, size), (0x46546C67, 2, len(b)))
        n = struct.unpack("<I", b[12:16])[0]
        doc = json.loads(b[20:20 + n])
        acc = doc["accessors"]
        self.assertEqual((acc[0]["count"], acc[3]["count"], n % 4), (8, 36, 0))
        self.assertAlmostEqual(acc[0]["min"][1], 0, places=5)
        body = b[20 + n + 8:]
        pos = np.frombuffer(body, "<f4", 24).reshape(8, 3)
        col = np.frombuffer(body, "<u2", 32, doc["bufferViews"][2]["byteOffset"]).reshape(8, 4)
        self.assertTrue((col[pos[:, 2] > 0][:, 0] > col[pos[:, 2] > 0][:, 2]).all())        # the red front looks to +Z

    def test_check_before_3d(self):
        im = picture()
        im.save(self.tmp / "a.png")
        r = self.s.easy_check3d(self.pid, pic=self.s.easy_upload(self.pid, self.tmp / "a.png", "a"))
        self.assertTrue(r["ok"] and all(n["ok"] for n in r["notes"]), r["notes"])
        two = Image.new("RGBA", (512, 512), (200, 200, 200, 255))
        d = ImageDraw.Draw(two)
        d.ellipse([40, 150, 200, 330], fill=(200, 20, 20, 255))
        d.ellipse([300, 150, 511, 330], fill=(20, 20, 200, 255))
        two.save(self.tmp / "b.png")
        r = self.s.easy_check3d(self.pid, pic=self.s.easy_upload(self.pid, self.tmp / "b.png", "b"))
        self.assertGreaterEqual(sum(not n["ok"] for n in r["notes"]), 1)


class SkillTests(Base):
    def test_lightning_turns_into_lava(self):
        c = skill.COMBOS[0]
        spec = skill.compose(c["recipe"], c["a"], c["b"], {})
        r = self.s.skill_preview(self.pid, spec)
        fr = [np.asarray(Image.open(__import__("io").BytesIO(__import__("base64").b64decode(u.split(",")[1])))) for u in r["frames"]]

        def share(a):
            px = a[a[..., 3] > 0][:, :3].astype(int)
            return ((px[:, 2] > px[:, 0]).mean(), ((px[:, 0] > 150) & (px[:, 2] < 90)).mean())
        self.assertGreater(share(fr[0])[0], .5)                 # starts blue
        late = fr[len(fr) // 2]
        self.assertGreater(share(late)[1], .3)                  # ends as lava
        self.assertEqual(share(late)[0], 0)
        self.assertEqual(r["hit"], 160)
        a = self.s.skill_save(self.pid, spec, "Thunder Magma")
        self.assertEqual((a["type"], a["animation"]["events"][0]["type"], a["qa"]["deterministic"]["status"]), ("effect", "hit", "passed"))

    def test_every_recipe_with_every_effect(self):
        for rid in skill.RECIPES:
            for b in skill.META:
                r = skill.render(skill.compose(rid, {"builder": "fireball"}, {"builder": b}), lambda c: self.s._skill_source(self.pid, c))
                self.assertLessEqual(len(r[0].frames), skill.MAX_FRAMES, (rid, b))
        for c in skill.COMBOS:
            self.s.skill_preview(self.pid, skill.compose(c["recipe"], c["a"], c["b"], c["options"]))

    def test_change_keeps_a_version_and_own_skills_can_be_combined(self):
        a = ops.call(self.s, "skill_create", {"project": self.pid, "name": "X", "recipe": "strike_spread", "a": "lightning_strike", "b": "lava_burn"})
        b = ops.call(self.s, "skill_change", {"project": self.pid, "asset": a["id"], "options": {"strikes": 3}})
        self.assertEqual(b["id"], a["id"])
        x = self.s.ws.get_asset(self.pid, a["id"])
        self.assertEqual((len(x["versions"]) >= 1, len(x["skill"]["clips"])), (True, 4))
        ops.call(self.s, "skill_change", {"project": self.pid, "asset": a["id"], "clips": [{"id": "b", "scale": .5}]})
        self.assertEqual(self.s.ws.get_asset(self.pid, a["id"])["skill"]["clips"][-1]["scale"], .5)
        c = ops.call(self.s, "skill_create", {"project": self.pid, "name": "Y", "recipe": "shot_burst", "a": "fireball", "b": a["id"]})
        self.assertEqual(self.s.ws.get_asset(self.pid, c["id"])["derived_from"]["asset_id"], a["id"])

    def test_bad_specs(self):
        ok = {"source": {"builder": "fireball"}}
        for spec in ({}, {"clips": []}, {"clips": [{"source": {}}]}, {"clips": [{**ok, "speed": 99}]}, {"clips": [{**ok, "nope": 1}]}, {"clips": [{**ok, "become": "zz"}]},
                     {"clips": [ok] * 20}, {"clips": [{**ok, "start": float("nan")}]}, {"clips": [{**ok, "off": True}]}, {"clips": [{**ok, "x": 400}, {**ok, "x": -400}]}):
            with self.assertRaises(StudioError, msg=spec):
                self.s.skill_preview(self.pid, spec)


class AgentTests(Base):
    def test_rights(self):
        call = lambda n, a: ops.call(self.s, n, a)        # noqa: E731
        with self.assertRaises(StudioError) as e:
            call("env_install", {"component": "comfyui"})
        self.assertEqual(e.exception.code, "agent_not_allowed")
        a = self.potion()["id"]
        with self.assertRaises(StudioError) as e:
            call("asset_decide", {"project": self.pid, "asset": a, "decision": "approved"})
        self.assertEqual(e.exception.code, "human_only")
        t = ACTOR.set("agent")
        try:
            with self.assertRaises(StudioError):
                self.s.flow.update({"agent": {"review": True}})
            self.assertFalse(self.s.flow.rights()["review"])
        finally:
            ACTOR.reset(t)
        self.s.flow.update({"agent": {"review": True, "settings": True, "delete": False}})
        t = ACTOR.set("agent")
        try:
            call("asset_decide", {"project": self.pid, "asset": a, "decision": "approved"})
            self.assertEqual(self.s.ws.get_asset(self.pid, a)["qa"]["manual"]["by"], "agent")       # never shown as the person's
            with self.assertRaises(StudioError):
                call("asset_delete", {"project": self.pid, "assets": [a]})
            call("flow_set", {"values": {"daily_limit": 5, "agent": {"install": True}}})
            self.assertFalse(self.s.flow.rights()["install"])
            for k in ("codex_bin", "envs.comfyui_args", "envs.hf_endpoint", "workspace"):
                with self.assertRaises(StudioError, msg=k):
                    call("settings_set", {"values": {k: "x"}})
            with self.assertRaises(StudioError):
                call("connection_save", {"connection": {"type": "openai_chat", "key": "sk-1"}})
        finally:
            ACTOR.reset(t)

    def test_mcp_lists_reviews_only_when_allowed(self):
        import os
        from artstudio.mcp import server
        names = lambda core=False: {t["name"] for t in server.tool_defs(core)}      # noqa: E731
        cfg = self.tmp / "c.json"
        cfg.write_text(json.dumps({"workspace": str(self.s.ws.root)}), encoding="utf-8")
        old = {k: os.environ.pop(k, None) for k in ("ARTSTUDIO_WORKSPACE", "ARTSTUDIO_CONFIG")}
        os.environ["ARTSTUDIO_CONFIG"] = str(cfg)
        try:
            self.assertNotIn("asset_decide", names())
            self.s.flow.update({"agent": {"review": True}})
            self.assertIn("asset_decide", names())
            self.assertEqual(names(True), set(server.CORE))
            self.assertLessEqual(len(server.CORE), 40)
        finally:
            os.environ.pop("ARTSTUDIO_CONFIG")
            os.environ.update({k: v for k, v in old.items() if v is not None})

    def test_edit_everything_about_an_asset(self):
        call = lambda n, **a: ops.call(self.s, n, {"project": self.pid, **a})        # noqa: E731
        a = self.potion()["id"]
        call("asset_edit", asset=a, values={"name": "Elixir", "tags": ["x"]})
        call("asset_pixels", asset=a, edits=[{"frame": 0, "pixels": [[1, 1, "#ff0000"]]}])
        self.assertEqual(self.frames(a)[0][1, 1].tolist(), [255, 0, 0, 255])
        call("asset_pixels_clear", asset=a, frame=0)
        call("asset_frames", asset=a, edits=[{"op": "duplicate", "index": 0}, {"op": "fps", "fps": 10}])
        g = call("asset_get", asset=a, preview=True)
        self.assertEqual((g["name"], len(g["frames"]) >= 2, len(g["images"] if "images" in g else [1])), ("Elixir", True, 1))
        self.assertEqual(call("asset_list", query="elixir")["total"], 1)
        r = ops.call(self.s, "studio_tools", {"query": "skill"})
        self.assertIn("skill_create", [t["name"] for t in r["tools"]])
        self.assertTrue(ops.call(self.s, "studio_call", {"tool": "asset_list", "args": {"project": self.pid}})["assets"])
        with self.assertRaises(StudioError):
            ops.call(self.s, "studio_call", {"tool": "trash_purge", "args": {"keys": ["x"]}})
        ex = call("asset_export", assets=[a], name="pack")
        self.assertTrue(Path(ex["folder"]).is_dir(), ex)
        call("asset_delete", assets=[a])
        self.assertEqual(call("asset_list", query="elixir")["total"], 0)

    def test_every_changing_ui_route_has_an_agent_operation(self):
        """New buttons need an operation (or a reason in UI_ONLY), so agents can always do what a person can."""
        import re
        from artstudio.server import app
        table = {
            "projects": "project_create", "projects/P/settings": "project_update", "projects/P": "project_delete", "A": "asset_delete", "A/frames": "asset_frames", "A/pixels": "asset_pixels", "A/pixels/clear": "asset_pixels_clear",
            "A/recut": "asset_recut", "A/reprocess": "asset_reprocess", "A/replace": "asset_replace_frame", "A/regenerate": "asset_regenerate_frame", "A/decision": "asset_decide", "A/qa": "asset_check", "A/visual-review": "asset_visual_review",
            "A/layers": "asset_attach_effect", "A/restore": "asset_restore", "A/meta": "asset_edit", "A/replay": "asset_replay", "projects/P/procedural": "forge_create", "projects/P/import": "asset_import", "projects/P/generate": "generate_animation",
            "projects/P/batch": "generate_batch", "projects/P/export": "asset_export", "projects/P/characters": "character_create", "C/update": "character_update", "C/images": "character_image", "C/frame-as-candidate": "character_frame_candidate",
            "C/candidates/D/review": "character_candidate_review", "C/masters/D/replace": "character_master", "C/report": "character_report", "projects/P/packs/import": "pack_import", "forge/preview": "forge_preview", "projects/P/characters/from-reference": "motion_create",
            "projects/P/characters/from-description": "motion_create", "C/reference-candidates": "character_candidates", "C/pick-reference": "motion_pick_reference", "C/reference": "character_reference", "C/plan": "motion_plan", "C/plan/prompts": "motion_prompts",
            "C/plan/generate": "motion_generate_action", "prompt-preview": "prompt_preview", "J/cancel": "job_cancel", "J/retry": "job_retry", "workflows/import": "workflow_import", "workflows/D/check": "workflow_check", "workflows/D": "workflow_delete",
            "settings": "settings_set", "connections": "connection_save", "connections/test": "connection_test", "connections/D": "connection_delete", "envs/DO": "env_install", "flow": "flow_set", "flow/profiles": "flow_profile", "flow/profiles/D": "flow_profile",
            "queue/DO": "queue_control", "J/DO": "job_release", "projects/P/library/batch": "library_batch", "projects/P/library/collections": "library_collections", "projects/P/library/collections/D": "collection_delete", "projects/P/library/searches": "search_save",
            "trash/DO": "trash_purge", "storage/cleanup": "storage_cleanup", "projects/P/remix/preview": "remix_preview", "projects/P/remix/variants": "remix_ops", "projects/P/remix/save": "remix_create", "projects/P/remix/batch": "remix_batch", "projects/P/remix/ai": "remix_ai",
            "remix/presets": "remix_save_look", "remix/presets/D": "remix_save_look", "forge/variants": "forge_variants", "projects/P/prop3d": "prop_3d", "easy/setup": "env_setup", "easy/fix": "settings_set", "projects/P/easy/draw": "draw", "projects/P/easy/DO": "draw_keep",
            "projects/P/easy/build3d": "prop_3d", "skills/compose": "skill_preview", "projects/P/skills/DO": "skill_create"}
        missing = []
        for meth, rx, fn in app.ROUTES:
            p = rx.pattern.strip("^$").replace("\\.", ".")
            if meth not in ("POST", "DELETE") or re.match(r"/api/(ops|agent)/", p):
                continue
            p = re.sub(r"\(\?P<(\w+)>[^()]*\)", lambda m: {"pid": "P", "aid": "A", "cid": "C", "jid": "J", "do": "DO", "what": "DO"}.get(m[1], "D"), p)
            key = p.replace("/api/", "", 1).replace("projects/P/assets/A", "A").replace("projects/P/characters/C", "C").replace("jobs/J", "J").replace("connections/C", "connections/D").replace("collections/C", "collections/D")
            if key in table:
                self.assertIn(table[key], ops.BY_NAME, key)
            elif p not in ops_studio.UI_ONLY:
                missing.append(f"{meth} {p} ({fn.__name__})")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
