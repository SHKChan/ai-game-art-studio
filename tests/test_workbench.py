"""Settings, connections, AI flow control, remix, library, environments and the prop turner (all offline; servers and
TripoSR are test doubles)."""
import json
import os
import sys
import threading
import time
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_ai_server as fake  # noqa: E402
from helpers import KNIGHT, cleanup, mock_comfy, temp_workspace  # noqa: E402

from artstudio import connections, ops, remix, secrets, settings  # noqa: E402
from artstudio.config import Config  # noqa: E402
from artstudio.providers.base import GenerationError, GenerationRequest, JobContext  # noqa: E402
from artstudio.service import Studio  # noqa: E402
from artstudio.util import StudioError, read_json  # noqa: E402

ENV = ("ARTSTUDIO_WORKSPACE", "ARTSTUDIO_CONFIG", "ARTSTUDIO_SECRETS", "COMFYUI_URL", "ARTSTUDIO_CODEX", "ARTSTUDIO_PORT", "COMFYUI_TIMEOUT")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_workspace()
        self.old = {k: os.environ.pop(k, None) for k in ENV}
        os.environ["ARTSTUDIO_SECRETS"] = str(self.tmp / "secret" / "secrets.json")
        cfg = Config(workspace=str(self.tmp / "ws"))
        cfg.comfyui.url = "http://127.0.0.1:9"       # nothing listens there
        cfg.envs.root = str(self.tmp / "envs")
        self.s = Studio(cfg, workers=2, config_path=self.tmp / "studio.config.json")
        self.pid = self.s.ws.create_project("P")["id"]

    def tearDown(self):
        self.s.envs.shutdown()
        for k, v in self.old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        cleanup(self.tmp)

    def potion(self, name="Potion"):
        return self.s.procedural(self.pid, "potion", {}, name)

    def frames(self, aid):
        return self.s.remix_clip(self.pid, aid).frames


class SettingsTests(Base):
    def test_apply_saves_updates_and_keeps_other_keys(self):
        f = self.tmp / "studio.config.json"
        f.write_text(json.dumps({"assets_local": "", "comfyui": {"poll_interval_s": 3}, "mine": 1}), encoding="utf-8")
        r = settings.apply(self.s, {"comfyui.url": "http://10.0.0.5:8188/", "comfyui.job_timeout_s": "900", "envs.comfyui_autostart": True, "port": 9001})
        d = read_json(f)
        self.assertEqual(d["comfyui"], {"poll_interval_s": 3, "url": "http://10.0.0.5:8188", "job_timeout_s": 900})
        self.assertEqual(d["mine"], 1)
        self.assertEqual(self.s.registry.get("comfyui").http.base, "http://10.0.0.5:8188")     # in use at once
        self.assertEqual(r["restart_needed"], ["port"])
        self.assertEqual(self.s.cfg.port, 8870)

    def test_validation(self):
        for bad in ({"port": 5}, {"comfyui.url": "ftp://x"}, {"comfyui.url": "http://u:p@h"}, {"envs.comfyui_vram": "lots"}, {"nope": 1}, {"envs.root": "relative/dir"},
                    {"blender_bin": str(KNIGHT / "NOTICE.md")}, {"codex_bin": "/no/such/codex"}, {"envs.comfyui_autostart": "yes"}, {"log_level": "DEBUG"}):
            with self.assertRaises(StudioError, msg=str(bad)):
                settings.apply(self.s, bad)
        self.assertFalse((self.tmp / "studio.config.json").exists())

    def test_environment_variable_locks(self):
        os.environ["COMFYUI_URL"] = "http://a:1"
        rec = next(x for x in settings.describe(self.s)["settings"] if x["key"] == "comfyui.url")
        self.assertEqual(rec["locked_by"], "COMFYUI_URL")
        with self.assertRaises(StudioError):
            settings.apply(self.s, {"comfyui.url": "http://b:1"})


class ConnectionTests(Base):
    def setUp(self):
        super().setUp()
        self.srv, self.url = fake.serve()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def add(self, type_, path="", key=fake.KEY, **kw):
        return connections.save(self.s, {"name": kw.pop("name", type_), "type": type_, "base_url": self.url + path, **kw}, key)

    def gen(self, cid, refs=(), **params):
        out = self.tmp / "out"
        return self.s.registry.get(cid).generate(GenerationRequest("x", params, "a red knight", "blur", list(refs), None, None, out), JobContext())

    def test_key_is_never_stored_with_the_config_nor_shown(self):
        c = self.add("openai_image", "/v1", model="pix-1")
        self.assertTrue(c["key_set"])
        self.assertEqual(c["key_hint"], "…-123")
        texts = (self.tmp / "studio.config.json").read_text(encoding="utf-8") + json.dumps(c) + json.dumps(self.s.registry.describe(), default=str) + \
            json.dumps(ops.call(self.s, "flow_status", {}), default=str)
        self.assertNotIn(fake.KEY, texts)
        self.assertIn(fake.KEY, secrets.secrets_path().read_text(encoding="utf-8"))
        connections.delete(self.s, c["id"])
        self.assertNotIn(fake.KEY, secrets.secrets_path().read_text(encoding="utf-8"))
        self.assertNotIn(c["id"], self.s.registry.providers)

    def test_stored_key_is_not_sent_to_a_new_server(self):
        c = self.add("openai_image", "/v1", model="pix-1")
        rec = {k: v for k, v in c.items() if k not in ("key_set", "key_hint", "role")}
        with self.assertRaises(StudioError) as e:
            connections.save(self.s, {**rec, "base_url": "http://127.0.0.1:9/v1"})
        self.assertEqual(e.exception.code, "key_again")
        connections.save(self.s, {**rec, "name": "renamed"})                    # same server: key stays
        self.assertTrue(connections.load(self.s.cfg)[0]["name"] == "renamed" and connections.key_for(rec))
        srv2, url2 = fake.serve()
        try:
            r = connections.test(self.s, {**rec, "base_url": url2 + "/v1"})
            self.assertFalse(r["ok"])
            self.assertNotIn(fake.KEY, json.dumps([h for _, h, _ in fake.H.log]))
        finally:
            srv2.shutdown(); srv2.server_close()

    def test_probe(self):
        c = self.add("openai_image", "/v1", model="pix-1")
        r = connections.test(self.s, cid=c["id"])
        self.assertTrue(r["ok"] and "pix-1" in r["models"] and "code" not in r)
        self.assertEqual(connections.test(self.s, {"name": "x", "type": "openai_image", "base_url": self.url + "/v1", "model": "zzz"}, key=fake.KEY)["code"], "model_unlisted")
        self.assertEqual(connections.test(self.s, {"name": "x", "type": "openai_image", "base_url": self.url + "/v1", "model": "z"}, key="wrong")["code"], "auth_failed")
        self.assertFalse(connections.test(self.s, {"name": "x", "type": "a1111", "base_url": "http://127.0.0.1:9"})["ok"])

    def test_every_image_type_generates(self):
        ref = KNIGHT / "idle" / "poster.png"
        ids = [self.add("openai_image", "/v1", model="pix-1")["id"], self.add("gemini_image", "/gem", model="gem-img")["id"], self.add("a1111")["id"],
               self.add("http_json", "/free", options={"body": {"p": "{{prompt}}", "pic": "{{image}}", "s": "{{seed}}"}, "image_path": "result.picture", "takes_image": True})["id"],
               self.add("http_json", "/queued", name="q", options={"image_path": "out.images.0.url", "poll_url": self.url + "/job/{{id}}", "id_path": "task.id"})["id"]]
        for cid in ids:
            r = self.gen(cid)
            self.assertTrue(Path(r.images[0]).is_file(), cid)
        for cid in ids[:4]:
            r = self.gen(cid, [ref])
            self.assertTrue(Path(r.images[0]).is_file(), cid)
        with self.assertRaises(GenerationError) as e:
            self.gen(ids[4], [ref])
        self.assertEqual(e.exception.code, "no_reference_support")
        body = json.loads(next(b for p, _, b in fake.H.log if p == "/free"))
        self.assertEqual(body["p"], "a red knight")
        self.assertIsInstance(body["s"], int)

    def test_errors_are_readable_and_typed(self):
        c = self.add("openai_image", "/v1", model="pix-1")
        fake.H.fail = 429
        with self.assertRaises(GenerationError) as e:
            self.gen(c["id"])
        self.assertEqual(e.exception.code, "rate_limited")
        self.assertTrue(e.exception.retryable)
        self.assertIn("slow down", str(e.exception))
        fake.H.fail = None
        connections.save(self.s, {**{k: v for k, v in c.items() if k not in ("key_set", "key_hint", "role")}}, "wrong")
        with self.assertRaises(GenerationError) as e:
            self.gen(c["id"])
        self.assertEqual(e.exception.code, "auth_failed")

    def test_template_values_cannot_break_the_json(self):
        from artstudio.providers.custom import dig, fill
        self.assertEqual(fill({"a": ["{{prompt}}", "x {{prompt}} y"], "n": "{{seed}}"}, {"prompt": 'q" }{ \\', "seed": 5}), {"a": ['q" }{ \\', 'x q" }{ \\ y'], "n": 5})
        self.assertEqual(dig({"data": [{"b": 1}]}, "data.0.b"), 1)
        self.assertIsNone(dig({"data": []}, "data.0.b"))

    def test_text_connection_writes_prompts(self):
        c = self.add("openai_chat", "/v1", model="writer-1")
        ch = self.s.create_character_from_reference(self.pid, "Hero", KNIGHT / "idle" / "poster.png", description="a knight")
        from artstudio.actions import load_plan, save_plan
        plan = load_plan(self.s.ws, self.pid, ch["id"])
        plan["actions"] = [{"preset": "walk"}]
        save_plan(self.s.ws, self.pid, ch["id"], plan)
        self.s.flow.update({"routes": {"prompts": c["id"]}})
        p = self.s.write_action_prompts(self.pid, ch["id"], "auto")
        self.assertEqual(p["actions"][0]["prompt"], "FAKE-WRITER prompt walk")
        self.assertEqual(p["actions"][0]["poses"][0], "pose 1")
        self.assertEqual(p["identity_source"], "ai")

    def test_broken_hand_edited_entry_is_skipped(self):
        self.s.cfg.connections = [{"id": "api-x", "type": "nope"}, "junk", {"id": "api-ok", "name": "ok", "type": "a1111", "base_url": self.url}]
        self.s.reload_providers()
        self.assertIn("api-ok", self.s.registry.providers)


class FlowTests(Base):
    def setUp(self):
        super().setUp()
        self.srv, url = fake.serve()
        self.c = connections.save(self.s, {"name": "img", "type": "openai_image", "base_url": url + "/v1", "model": "pix-1"}, fake.KEY)["id"]
        self.a = self.potion()["id"]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def submit(self, **kw):
        return self.s.jobs.submit("remix_ai", {"asset_ids": [self.a], "prompt": "make it blue", "provider_id": self.c, "params": {}, **kw}, project_id=self.pid, budget=1)

    def test_rules_trace_and_ledger(self):
        self.s.flow.update({"rules": {"*": {"prefix": "GLOBAL", "negative": "guns"}, self.pid: {"suffix": "PROJECT"}}})
        j = self.s.jobs.wait(self.submit()["id"], 60)
        self.assertEqual(j["status"], "succeeded", j["error"])
        t = j["trace"][0]
        self.assertTrue(t["prompt"].startswith("GLOBAL ") and t["prompt"].endswith(" PROJECT") and "guns" in t["negative"] and t["ok"])
        self.assertTrue((self.s.flow.trace_dir(j["id"]) / t["image"]).is_file())
        self.assertIn(b"GLOBAL", next(b for p, _, b in fake.H.log if p == "/v1/images/edits"))
        self.assertEqual(self.s.flow.today(), {self.c: 1})
        self.s.jobs.clear()
        self.assertFalse(self.s.flow.trace_dir(j["id"]).exists())

    def test_daily_limits(self):
        self.s.flow.update({"daily_limit": 1})
        self.assertEqual(self.s.jobs.wait(self.submit()["id"], 60)["status"], "succeeded")
        j = self.s.jobs.wait(self.submit()["id"], 60)
        self.assertEqual((j["status"], j["error_code"]), ("failed", "daily_limit"))
        self.s.flow.update({"daily_limit": 0, "provider_limits": {self.c: 1}})
        self.assertEqual(self.s.jobs.wait(self.submit()["id"], 60)["error_code"], "daily_limit")
        self.s.flow.update({"provider_limits": {self.c: 0}})
        self.assertEqual(self.s.jobs.wait(self.submit()["id"], 60)["status"], "succeeded")

    def test_hold_release_edit(self):
        from artstudio.jobs import ACTOR
        self.s.flow.update({"hold": "agent"})
        tok = ACTOR.set("agent")
        try:
            held = self.submit()
        finally:
            ACTOR.reset(tok)
        self.assertEqual(held["status"], "held")
        self.assertEqual(self.s.jobs.wait(self.submit()["id"], 60)["status"], "succeeded")      # the person's own job runs
        n = len(fake.H.log)
        time.sleep(0.4)
        self.assertEqual(len(fake.H.log), n)
        self.s.jobs.edit(held["id"], {"params": {"size": "512x512"}}, budget=3)
        with self.assertRaises(StudioError):
            self.s.jobs.edit(held["id"], {"asset_ids": ["x"]})
        self.s.jobs.release(held["id"])
        j = self.s.jobs.wait(held["id"], 60)
        self.assertEqual((j["status"], j["budget"]), ("succeeded", 3))
        self.assertIn(b"512x512", [b for p, _, b in fake.H.log if p == "/v1/images/edits"][-1])
        self.s.flow.update({"hold": "all"})
        self.assertEqual(self.submit()["status"], "held")
        self.assertEqual(self.s.jobs.submit("procedural", {"builder": "potion"}, self.pid)["status"], "queued")      # free drawing never waits
        with self.assertRaises(StudioError) as e:          # an agent cannot release its own job
            ops.call(self.s, "job_release", {"job": self.submit()["id"]})
        self.assertEqual(e.exception.code, "agent_not_allowed")

    def test_pause_priority_rerun(self):
        self.s.jobs.pause(True)
        a, b = self.submit(), self.submit(prompt="second")
        time.sleep(0.3)
        self.assertEqual([self.s.jobs.get(x["id"])["status"] for x in (a, b)], ["queued", "queued"])
        self.s.jobs.prioritize(b["id"])
        order = sorted(self.s.jobs.waiting.items(), key=lambda kv: (-kv[1][1], kv[1][2]))
        self.assertEqual(order[0][0], b["id"])
        self.assertTrue(self.s.jobs._read_state()["paused"])
        self.s.jobs.cancel(a["id"])
        self.s.jobs.pause(False)
        self.assertEqual(self.s.jobs.wait(b["id"], 60)["status"], "succeeded")
        self.assertEqual(self.s.jobs.get(a["id"])["status"], "cancelled")
        r = self.s.jobs.rerun(b["id"], {"params": {"size": "auto"}})
        self.assertEqual(self.s.jobs.wait(r["id"], 60)["rerun_of"], b["id"])

    def test_env_lane_does_not_block_drawing(self):
        ev = threading.Event()
        self.s.jobs.handlers["env_install"] = lambda p, ctx, b, j: ev.wait(20) and {}
        e1, e2 = (self.s.jobs.submit("env_install", {"component": "x"}) for _ in range(2))
        j = self.s.jobs.submit("procedural", {"builder": "potion"}, self.pid)
        self.assertEqual(self.s.jobs.wait(j["id"], 60)["status"], "succeeded")
        self.assertEqual(self.s.jobs.get(e2["id"])["status"], "queued")         # installs run one at a time
        ev.set()
        self.s.jobs.wait(e2["id"], 20)

    def test_profiles_and_routes(self):
        p = self.s.flow.save_profile({"name": "Final", "provider_id": self.c, "params": {"size": "2048x2048", "x": ""}})
        self.s.flow.update({"routes": {"remix": "profile:" + p["id"]}})
        self.assertEqual(self.s.flow.resolve("remix", "auto", None, {"work_size": 512}), (self.c, None, {"size": "2048x2048", "work_size": 512}))
        self.assertEqual(self.s.flow.resolve("frames", None)[0], "codex")
        self.assertEqual(self.s.jobs.wait(self.submit(provider_id="auto")["id"], 60)["status"], "succeeded")
        for bad in ({"routes": {"remix": "ghost"}}, {"routes": {"zzz": ""}}, {"defaults": {"target_height": 3}}, {"hold": "x"}, {"what": 1}, {"daily_limit": -1}):
            with self.assertRaises(StudioError):
                self.s.flow.update(bad)
        self.s.flow.delete_profile(p["id"])
        self.assertEqual(self.s.flow.load()["routes"]["remix"], "")

    def test_plan_defaults(self):
        from artstudio.actions import load_plan
        self.s.flow.update({"defaults": {"target_height": 96}})
        c = self.s.ws.create_character(self.pid, "C")
        self.assertEqual(load_plan(self.s.ws, self.pid, c["id"])["settings"]["target_height"], 96)


class RemixTests(Base):
    def test_every_step_with_defaults_and_presets(self):
        a, b = self.potion()["id"], self.s.procedural(self.pid, "fireball", {}, "Fire")["id"]
        for aid in (a, b):
            for o in remix.OPS.values():
                st = {"op": o.id, **({"asset": b if aid == a else a} if any(p["key"] == "asset" for p in o.params) else {})}
                r = self.s.remix_preview(self.pid, aid, [st])
                self.assertTrue(r["frames"], o.id)
                self.assertEqual(len(r["frames"]), len(r["durations"]))
                x, y = r["pivot"]
                self.assertTrue(0 <= x < r["size"][0] and 0 <= y < r["size"][1], o.id)
            self.assertFalse([v for v in self.s.remix_variants(self.pid, aid)["variants"] if v.get("error")])

    def test_steps_do_what_they_say(self):
        a = self.potion()["id"]
        src = self.s.remix_clip(self.pid, a)
        w, h = src.size

        def run(*chain):
            return self.s._remix_run(self.pid, a, list(chain))[0]
        self.assertEqual(run({"op": "scale", "factor": 3}).size, (w * 3, h * 3))
        self.assertTrue(np.array_equal(run({"op": "scale", "factor": 2}).frames[0][::2, ::2], src.frames[0]))
        self.assertTrue(np.array_equal(run({"op": "flip"}, {"op": "flip"}).frames[0], src.frames[0]))
        self.assertTrue(np.array_equal(run(*[{"op": "rotate", "degrees": 90}] * 4).frames[0], src.frames[0]))
        n = (src.frames[0][..., 3] > 0).sum()
        self.assertGreater((run({"op": "outline", "width": 1}).frames[0][..., 3] > 0).sum(), n)
        self.assertLessEqual(len(remix.palette_of(run({"op": "palette_limit", "colors": 4}), 99)), 4)
        self.assertTrue(np.array_equal(run({"op": "adjust"}).frames[0][..., 3], src.frames[0][..., 3]))
        self.assertLessEqual(np.abs(run({"op": "adjust"}).frames[0].astype(int) - src.frames[0].astype(int)).max(), 1)
        pal = remix.palette_of(src)
        c = run({"op": "palette_swap", "map": {pal[0]: "#00ff00"}, "tolerance": 0})
        self.assertIn("#00ff00", remix.palette_of(c))
        self.assertNotIn(pal[0], remix.palette_of(c, 999))
        self.assertEqual(len(run({"op": "spin", "frames": 6}).frames), 6)
        off = run({"op": "scale", "factor": 2, "off": True})
        self.assertEqual(off.size, (w, h))

    def test_layer_merges_both_timelines(self):
        def clip(ms, n, col, size=8):
            fr = []
            for i in range(n):
                f = np.zeros((size, size, 4), np.uint8)
                f[i % size, :] = [*col, 255]
                fr.append(f)
            return remix.Clip(fr, [ms] * n, (4, 7))
        lay = clip(150, 2, (0, 255, 0))
        c = remix.apply_chain(clip(100, 3, (255, 0, 0)), remix.normalize_chain([{"op": "layer", "asset": "x", "align": "corner"}]), remix.Context(lambda _: lay))
        self.assertEqual(sum(c.durations), 300)
        self.assertEqual(c.durations, [100, 50, 50, 100])
        c = remix.apply_chain(clip(100, 3, (255, 0, 0)), remix.normalize_chain([{"op": "layer", "asset": "x", "align": "corner", "start_ms": 200, "repeat": False}]), remix.Context(lambda _: lay))
        self.assertEqual(sum(c.durations), 300)
        self.assertFalse((c.frames[0][..., 1] > 0).any())
        self.assertTrue((c.frames[-1][..., 1] > 0).any())
        c = remix.apply_chain(clip(100, 1, (255, 0, 0)), remix.normalize_chain([{"op": "layer", "asset": "x", "align": "corner", "dx": -5}]), remix.Context(lambda _: lay))
        self.assertEqual(len(c.frames), 2)              # a still picture takes the layer's animation
        self.assertGreater(c.size[0], 8)                # and the canvas grows instead of cutting it off

    def test_save_new_replace_and_restore(self):
        a = self.potion()
        n = self.s.remix_save(self.pid, a["id"], [{"op": "outline"}, {"op": "bob"}], "Outlined")
        self.assertEqual(n["derived_from"]["asset_id"], a["id"])
        self.assertEqual([x["op"] for x in n["remix"]["chain"]], ["outline", "bob"])
        self.assertTrue(np.array_equal(self.frames(n["id"])[0], self.s._remix_run(self.pid, a["id"], [{"op": "outline"}, {"op": "bob"}])[0].frames[0]))
        self.assertNotEqual(n["qa"]["deterministic"]["status"], "failed")
        before = self.frames(a["id"])[0]
        r = self.s.remix_save(self.pid, a["id"], [{"op": "tint", "strength": 1}], replace=True)
        self.assertEqual(r["id"], a["id"])
        self.assertFalse(np.array_equal(self.frames(a["id"])[0], before))
        self.s.ws.restore_version(self.pid, a["id"], r["_redo"]["kept_as_version"])
        self.assertTrue(np.array_equal(self.frames(a["id"])[0], before))
        self.assertEqual(len(self.s.ws.list_assets(self.pid)), 2)       # no helper asset left behind

    def test_bad_chains(self):
        a = self.potion()["id"]
        for bad in ([{"op": "nope"}], [{"op": "scale", "factor": 99}], [{"op": "scale", "zoom": 1}], [{"op": "tint", "color": "red"}], "x", [{"op": "layer"}], [{"op": "layer", "asset": "ghost"}],
                    [{"op": "canvas", "width": 1, "height": 1}] * 2 + [{"op": "fade"}], [{"op": "scale", "factor": 8}] * 3, [{"op": "frames", "first": 9}]):
            with self.assertRaises(StudioError, msg=str(bad)):
                self.s.remix_save(self.pid, a, bad)
        self.assertEqual(len(self.s.ws.list_assets(self.pid)), 1)

    def test_batch_and_user_preset(self):
        ids = [self.potion(f"P{i}")["id"] for i in range(2)]
        p = self.s.save_remix_preset("Mine", [{"op": "glow"}])
        self.assertTrue(any(x["id"] == p["id"] for x in self.s.remix_presets()))
        j = self.s.jobs.submit("remix", {"asset_ids": ids + ["ghost"], "chains": [{"name": "A", "chain": [{"op": "glow"}]}, {"name": "B", "chain": [{"op": "flip"}]}]}, self.pid)
        r = self.s.jobs.wait(j["id"], 60)["result"]
        self.assertEqual((len(r["asset_ids"]), len(r["failed"])), (4, 2))
        self.s.delete_remix_preset(p["id"])

    def test_ai_redraw_keeps_place_size_and_timing(self):
        srv, url = fake.serve()
        try:
            c = connections.save(self.s, {"name": "img", "type": "openai_image", "base_url": url + "/v1", "model": "pix-1"}, fake.KEY)["id"]
            src = self.s.procedural(self.pid, "fireball", {}, "Fire")
            a = self.s.remix_ai(self.pid, src["id"], "make it blue", c)
            x, y = self.frames(src["id"]), self.frames(a["id"])
            self.assertEqual(len(x), len(y))
            self.assertEqual([f["duration_ms"] for f in a["animation"]["frames"]], [f["duration_ms"] for f in src["animation"]["frames"]])
            same = np.mean([((p[..., 3] > 0) == (q[..., 3] > 0)).mean() for p, q in zip(x, y)])
            self.assertGreater(same, 0.985)
            self.assertFalse(np.array_equal(x[2], y[2]))
            self.assertEqual(a["remix"]["ai"]["provider"], c)
            self.assertFalse(a["provider"]["is_test_fixture"])
        finally:
            srv.shutdown(); srv.server_close()

    def test_forge_variants(self):
        r = self.s.forge_variants("fireball", {}, 4, seed=3)
        self.assertEqual(len(r["variants"]), 4)
        self.assertEqual([v["params"] for v in r["variants"]], [v["params"] for v in self.s.forge_variants("fireball", {}, 4, seed=3)["variants"]])


class LibraryTests(Base):
    def test_batch_collections_and_favourites(self):
        ids = [self.potion(f"P{i}")["id"] for i in range(3)]
        L = self.s.library
        c = L.save_collection(self.pid, "Boss", None, ids[:1])
        L.batch(self.pid, "collect", ids, c["id"])
        L.batch(self.pid, "favorite", ids[:2])
        self.assertEqual(L.get(self.pid)["collections"][0]["assets"], ids)
        L.batch(self.pid, "tag_add", ids, ["Boss Fight", "中文"])
        self.assertIn("boss-fight", self.s.ws.get_asset(self.pid, ids[0])["tags"])
        L.batch(self.pid, "tag_remove", ids, ["boss-fight"])
        self.assertNotIn("boss-fight", self.s.ws.get_asset(self.pid, ids[0])["tags"])
        L.batch(self.pid, "rename", ids, "{name}-{nn}")
        self.assertEqual(self.s.ws.get_asset(self.pid, ids[1])["name"], "P1-02")
        r = L.batch(self.pid, "delete", [ids[0], "ghost"])
        self.assertEqual((r["done"], list(r["failed"])), ([ids[0]], ["ghost"]))
        self.assertEqual(L.get(self.pid)["collections"][0]["assets"], ids[1:])
        with self.assertRaises(StudioError):
            L.batch(self.pid, "delete", [])
        with self.assertRaises(StudioError):
            L.save_collection(self.pid, "Boss")

    def test_trash_restore_purge(self):
        a = self.potion()["id"]
        before = self.frames(a)[0]
        self.s.library.batch(self.pid, "delete", [a])
        items = self.s.library.trash_list(self.pid)["items"]
        self.assertEqual(items[0]["asset_id"], a)
        self.assertTrue(self.s.library.trash_thumb(items[0]["key"]).is_file())
        self.assertEqual(self.s.library.trash_restore([items[0]["key"]])["restored"], [a])
        self.assertTrue(np.array_equal(self.frames(a)[0], before))
        self.s.library.batch(self.pid, "delete", [a])
        for bad in ("../../projects", "x", ".."):
            with self.assertRaises(StudioError):
                self.s.library.trash_purge([bad])
        self.assertEqual(self.s.library.trash_purge()["deleted"], 1)
        self.assertEqual(self.s.library.trash_list()["items"], [])

    def test_copy_move_duplicates_storage(self):
        a = self.potion()["id"]
        p2 = self.s.ws.create_project("Q")["id"]
        d = self.s.library.batch(self.pid, "duplicate", [a])["created"][0]
        g = self.s.library.duplicates(self.pid)["groups"]
        self.assertEqual([x["id"] for x in g[0]], [a, d])
        n = self.s.library.batch(self.pid, "move_to", [a], p2)["created"][0]
        self.assertEqual(self.s.ws.get_asset(p2, n)["project_id"], p2)
        self.s.forge_redo(p2, n, {"edits": {"hue": 60}})                 # the moved recipe still works
        with self.assertRaises(StudioError):
            self.s.ws.get_asset(self.pid, a)
        st = self.s.library.storage()
        self.assertGreater(st["parts"]["projects"], 0)
        self.assertGreater(st["parts"]["trash"], 0)
        self.s.forge_thumbnail("potion")
        self.assertGreater(self.s.library.cleanup(["cache", "temp", "jobs"])["freed"], 0)
        self.assertEqual(len(self.s.library.trash_list()["items"]), 1)      # clean-up never touches the trash


class EnvTests(Base):
    def comfy(self, where, py=True):
        d = self.tmp / where
        (d / "comfy").mkdir(parents=True)
        for f in ("main.py", "nodes.py"):
            (d / f).write_text("", encoding="utf-8")
        (d / "comfyui_version.py").write_text('__version__ = "0.9"', encoding="utf-8")
        if py:
            from artstudio.envs.service import venv_python
            p = venv_python(d / ".venv")
            p.parent.mkdir(parents=True)
            p.write_text("", encoding="utf-8")
        return d

    def test_status_adopt(self):
        st = {c["id"]: c["state"] for c in self.s.envs.status()["components"]}
        self.assertEqual(st, {"comfyui": "missing", "triposr": "missing"})
        d = self.comfy("portable/ComfyUI")
        with self.assertRaises(StudioError):
            self.s.envs.adopt(str(self.tmp))
        r = self.s.envs.adopt(f'"{d.parent}"')          # the folder around it, pasted with quotes
        self.assertEqual((r["components"][0]["state"], r["components"][0]["version"]), ("stopped", "0.9"))
        self.assertEqual(read_json(self.tmp / "studio.config.json")["envs"]["comfyui_dir"], str(d))

    def test_start_needs_a_local_address_and_stop_only_own(self):
        self.s.envs.adopt(str(self.comfy("ComfyUI")))
        self.s.cfg.comfyui.url = "http://192.168.1.9:8188"
        self.s.reload_providers()
        with self.assertRaises(StudioError) as e:
            self.s.envs._args(Path("."))
        self.assertEqual(e.exception.code, "remote_comfy")
        with self.assertRaises(StudioError) as e:
            self.s.envs.stop()
        self.assertEqual(e.exception.code, "not_managed")

    def test_managed_process_lifecycle(self):
        from artstudio.envs import service
        d = self.comfy("ComfyUI", py=False)
        root = Path(__file__).resolve().parents[1]
        (d / "main.py").write_text(f"import sys; sys.path.insert(0, {str(root / 'mock_comfyui')!r})\nfrom server import serve\n"
                                   "serve(int(sys.argv[sys.argv.index('--port') + 1]), None, 'ok').serve_forever()\n", encoding="utf-8")
        import socket
        with socket.socket() as x:
            x.bind(("127.0.0.1", 0))
            port = x.getsockname()[1]
        self.s.cfg.comfyui.url = f"http://127.0.0.1:{port}"
        self.s.reload_providers()
        self.s.envs._remember(comfyui_dir=str(d), comfyui_python=sys.executable)
        self.assertEqual(self.s.envs.start(wait=30)["state"], "running")
        c = self.s.envs.comfy_state()
        self.assertTrue(c["managed"] and c["is_mock"])
        # a studio that starts later recognises the ComfyUI an earlier one left running, and can stop it
        from artstudio.envs import EnvService
        proc, later = self.s.envs.proc, EnvService(self.s)
        self.assertTrue(later.comfy_state()["managed"])
        threading.Thread(target=proc.wait, daemon=True).start()      # reap it, as init would for an orphan
        later.stop()
        self.assertIsNotNone(proc.wait(10))
        self.assertEqual(self.s.envs.start(wait=30)["state"], "running")
        self.assertEqual(self.s.envs.stop()["state"], "stopped")
        self.assertFalse(self.s.registry.get("comfyui").status().available)
        (d / "main.py").write_text("raise SystemExit('no module named torch')", encoding="utf-8")
        with self.assertRaises(StudioError) as e:
            self.s.envs.start(wait=20)
        self.assertEqual(e.exception.code, "comfy_crashed")
        self.assertIn("torch", str(e.exception))
        self.assertTrue(service.is_comfy(d))

    def test_download_resume_and_refusals(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        data, seen = os.urandom(3_000_000), []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                r = self.headers.get("Range")
                seen.append(r)
                if self.path == "/page":
                    self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<html>"); return
                if self.path == "/none":
                    self.send_response(404); self.end_headers(); return
                a = int(r[6:-1]) if r else 0
                self.send_response(206 if r else 200)
                self.send_header("Content-Length", str(len(data) - a)); self.end_headers()
                self.wfile.write(data[a:1_500_000] if not r else data[a:])       # the first answer breaks off half way
                if not r:
                    self.close_connection = True
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        u = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            from artstudio.envs.download import fetch
            dst = self.tmp / "m.safetensors"
            fetch(u + "/f", dst, JobContext())
            self.assertEqual(dst.read_bytes(), data)
            self.assertTrue(seen[1].startswith("bytes="))
            for p in ("/page", "/none"):
                with self.assertRaises(GenerationError):
                    fetch(u + p, self.tmp / "x.bin", JobContext())
            with self.assertRaises(GenerationError):
                fetch(u + "/f", self.tmp / "y.bin", JobContext(), sha256="0" * 64)
            self.s.envs.adopt(str(self.comfy("ComfyUI")))
            j = self.s.envs.download_model(url=u + "/models/a.safetensors", folder="checkpoints")
            self.assertEqual(self.s.jobs.wait(j["id"], 30)["status"], "succeeded")
            self.assertTrue(any(c["models"]["checkpoints"] for c in self.s.envs.status()["components"][:1]))
        finally:
            srv.shutdown(); srv.server_close()
        for kw, code in (({"url": u + "/a.ckpt", "folder": "checkpoints"}, "pickle_model"), ({"url": u + "/a.exe", "folder": "checkpoints"}, "bad_setting"),
                         ({"url": u + "/a.safetensors", "folder": "../x"}, "bad_request"), ({"url": u + "/a.safetensors", "folder": "loras", "filename": "../../a.safetensors"}, "bad_setting"),
                         ({"url": "file:///etc/passwd", "folder": "loras"}, "bad_url")):
            with self.assertRaises(StudioError) as e:
                self.s.envs.download_model(**kw)
            self.assertEqual(e.exception.code, code, kw)

    def test_source_archive_and_failed_step(self):
        z = self.tmp / "src.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("Repo-main/tsr/system.py", "x")
        from artstudio.envs import service
        old, service.fetch = service.fetch, lambda url, dst, ctx, **k: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(z.read_bytes()))
        try:
            dst = self.s.envs.root / "TripoSR"
            self.s.envs._source("a/TripoSR", dst, lambda p: (p / "tsr" / "system.py").is_file(), JobContext(), ref=None, span=(0, 1))
            self.assertTrue((dst / "tsr" / "system.py").is_file())
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("../evil.py", "x")
            with self.assertRaises(StudioError):
                self.s.envs._source("a/Other", self.s.envs.root / "Other", lambda p: False, JobContext(), ref=None, span=(0, 1))
        finally:
            service.fetch = old
        with self.assertRaises(GenerationError) as e:
            self.s.envs._run([sys.executable, "-c", "print('fine'); print('ERROR: no wheel'); raise SystemExit(3)"], JobContext(), self.tmp / "l.log", at=0, to=1, label="Step")
        self.assertIn("no wheel", str(e.exception))
        ctx = JobContext()
        threading.Timer(0.6, ctx.cancel_event.set).start()
        from artstudio.providers.base import Cancelled
        t0 = time.time()
        with self.assertRaises(Cancelled):
            self.s.envs._run([sys.executable, "-c", "import time; time.sleep(60)"], ctx, self.tmp / "l.log", at=0, to=1, label="Step")
        self.assertLess(time.time() - t0, 15)

    def test_installing_needs_a_permission(self):
        self.assertEqual({n: ops.BY_NAME[n].perm for n in ("env_status", "env_install", "connection_save", "settings_set", "trash_purge")},
                         {"env_status": "", "env_install": "install", "connection_save": "settings", "settings_set": "settings", "trash_purge": "purge"})
        self.assertFalse(any(self.s.flow.rights()[k] for k in ("install", "settings", "review", "purge")))
        self.assertNotIn("delete", next(p for p in ops.BY_NAME["library_batch"].params if p.name == "action").choices)


class Prop3DTests(Base):
    def test_turnaround_from_picture_and_again_from_the_mesh(self):
        from artstudio.envs import service
        d = self.s.envs.root / "TripoSR"
        for f in ("tsr/system.py", "weights/model.ckpt", "weights/config.yaml"):
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_text("", encoding="utf-8")
        self.assertEqual(self.s.envs.tripo_state()["state"], "broken")
        (d / "studio_install.json").write_text('{"ok": true}', encoding="utf-8")
        self.s.envs._remember(triposr_python=sys.executable)
        fk = self.tmp / "fk"
        fk.mkdir()
        (fk / "triposr_run.py").write_text((Path(__file__).parent / "fake_triposr.py").read_text(encoding="utf-8"), encoding="utf-8")
        a = self.potion()["id"]
        old, service.HERE = service.HERE, fk
        try:
            r = self.s.prop3d(self.pid, asset=a, views=8, size=48)
        finally:
            service.HERE = old
        x = self.s.ws.get_asset(self.pid, r["asset_id"])
        self.assertEqual((len(x["animation"]["frames"]), x["animation"]["canvas"]), (8, [48, 48]))
        self.assertTrue(x["provider"]["is_test_fixture"])
        fr = self.frames(x["id"])
        mean = [f[f[..., 3] > 0][:, :3].mean(0) for f in fr]
        self.assertGreater(mean[0][0], mean[0][2])       # front is red
        self.assertGreater(mean[4][2], mean[4][0])       # back is blue
        r2 = self.s.prop3d(self.pid, mesh_from=x["id"], views=4, size=32, split=True)
        self.assertEqual([self.s.ws.get_asset(self.pid, i)["animation"]["direction"] for i in r2["asset_ids"]], ["south", "east", "north", "west"])
        with self.assertRaises(StudioError):
            self.s.prop3d(self.pid, mesh_from=a)


class ComfyCompatTests(Base):
    def test_uploads_are_not_checked_against_the_server_list(self):
        """A real ComfyUI lists only files directly in input/, never uploads in a subfolder (found with ComfyUI 0.50)."""
        from artstudio.comfy.workflows import validate_against_server
        t = self.s.registry.workflows.get("sd-image-to-image")
        info = {n: {"input": {"required": {}}} for n in t["required_nodes"]}
        info["LoadImage"]["input"]["required"]["image"] = [["example.png"]]
        t["workflow"]["10"]["inputs"]["image"] = "artstudio/sheet.png"
        self.assertTrue(validate_against_server(t, info)["ok"])

    def test_extra_server_and_model_lists(self):
        srv, url = mock_comfy()
        try:
            c = connections.save(self.s, {"name": "Tower", "type": "comfyui", "base_url": url})
            p = self.s.registry.get(c["id"])
            self.assertTrue(p.status().available)
            self.assertEqual(p.http.prefix, "")          # the double has no /api routes; current servers do
            self.assertIn("checkpoints", p.model_lists())
            self.assertEqual(p.describe()["family"], "comfyui")
        finally:
            srv.shutdown(); srv.server_close()


class HttpTests(Base):
    def setUp(self):
        super().setUp()
        from urllib import request
        from artstudio.server.app import AGENT_TOKEN, TOKEN, make_server
        self.srv = make_server(self.s, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.u = f"http://127.0.0.1:{self.srv.server_address[1]}"

        def call(path, body=None, agent=False, method=None):
            h = {"Authorization": f"Bearer {AGENT_TOKEN}"} if agent else {"Cookie": f"artstudio={TOKEN}"}
            r = request.Request(self.u + path, data=json.dumps(body).encode() if body is not None else None, headers={**h, "Content-Type": "application/json", "X-Studio-Lang": "zh-CN"}, method=method)
            from urllib.error import HTTPError
            try:
                with request.urlopen(r, timeout=60) as x:
                    d = x.read()
                    return x.status, json.loads(d) if "json" in x.headers["Content-Type"] else d
            except HTTPError as e:
                return e.code, json.loads(e.read())
        self.call = call

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def test_routes(self):
        a = self.potion()["id"]
        P = f"/api/projects/{self.pid}"
        for path in ("/api/settings", "/api/connections", "/api/envs", "/api/flow", "/api/remix/ops", "/api/trash", "/api/storage", P + "/library", P + "/library/duplicates", "/api/envs/log/comfyui"):
            self.assertEqual(self.call(path)[0], 200, path)
        self.assertEqual(self.call(P + "/remix/preview", {"asset": a, "chain": [{"op": "outline"}]})[0], 200)
        code, r = self.call(P + "/remix/save", {"asset": a, "chain": [{"op": "outline"}], "name": "New"})
        self.assertEqual((code, r["name"]), (200, "New"))
        code, r = self.call(P + "/remix/preview", {"asset": a, "chain": [{"op": "scale", "factor": 99}]})
        self.assertEqual((code, r["code"]), (400, "bad_remix"))
        code, r = self.call("/api/settings", {"values": {"port": 1}})
        self.assertIn("端口", r["error"])
        self.assertEqual(self.call("/api/trash/purge", {"all": True})[0], 400)          # needs confirm
        self.assertEqual(self.call(P + "/prop3d", {"asset": a})[1]["code"], "triposr_missing")

    def test_agents_cannot_reach_the_human_routes(self):
        for path in ("/api/settings", "/api/connections", "/api/envs/install", "/api/trash/purge", "/api/flow"):
            self.assertEqual(self.call(path, {}, agent=True)[0], 401, path)
        a = self.potion()["id"]
        code, r = self.call("/api/agent/ops/remix_create", {"project": self.pid, "asset": a, "preset": "ice", "preview": True}, agent=True)
        self.assertEqual(code, 200, r)
        self.assertTrue(r["images"][0].startswith("data:image/png"))
        self.assertEqual(self.call("/api/agent/ops/library_batch", {"project": self.pid, "action": "delete", "assets": [a]}, agent=True)[0], 400)


if __name__ == "__main__":
    unittest.main()
