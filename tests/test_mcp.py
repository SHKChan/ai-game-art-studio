"""P3: MCP server (stdlib JSON-RPC), agent HTTP channel, Pixel Forge redo + versions, review inbox for assets,
`mcp install` for Claude Code / Codex. The studio runs in-process here (no subprocess spawn)."""
import io
import json
import os
import threading
import unittest
from pathlib import Path

from helpers import cleanup, studio, temp_workspace

from artstudio import ops
from artstudio.util import StudioError


class ForgeRedoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_workspace()
        cls.s = studio(cls.tmp)
        cls.pid = cls.s.ws.create_project("Redo")["id"]

    @classmethod
    def tearDownClass(cls):
        cleanup(cls.tmp)

    def test_redo_in_place_keeps_version_and_restores(self):
        a = self.s.procedural(self.pid, "fireball", {}, "Fire")
        a["tags"].append("hand-tag")
        self.s.ws.save_asset(a)
        r = self.s.forge_redo(self.pid, a["id"], {"params": {"frames": 6}, "edits": {"hue": 120}}, note="greener")
        self.assertEqual(r["id"], a["id"])
        self.assertEqual(r["procedural"]["params"], {"frames": 6})
        self.assertEqual(r["procedural"]["edits"], {"hue": 120})
        self.assertEqual(len(r["animation"]["frames"]), 6)
        self.assertIn("hand-tag", r["tags"])
        v = r["versions"][-1]
        self.assertTrue(v["full"])
        self.assertEqual(v["recipe"]["params"], {})
        self.assertEqual([x["id"] for x in self.s.ws.list_assets(self.pid)].count(a["id"]), 1)
        self.assertEqual(len(self.s.ws.list_assets(self.pid)), 1, "the temporary build must not stay in the project")
        back = self.s.ws.restore_version(self.pid, a["id"], v["version"])
        self.assertEqual(len(back["animation"]["frames"]), 8)
        self.assertEqual(back["procedural"]["params"], {})
        from artstudio.animation import load_frames
        self.assertEqual(len(load_frames(self.s.ws, back)), 8)
        with self.assertRaises(StudioError):          # 'created' holds the empty manifest
            self.s.ws.restore_version(self.pid, a["id"], 1)

    def test_redo_rules(self):
        a = self.s.procedural(self.pid, "fireball", {}, "Fire 2")
        with self.assertRaises(StudioError) as e:
            self.s.forge_redo(self.pid, a["id"], {"edits": {}})
        self.assertEqual(e.exception.code, "no_change")
        with self.assertRaises(StudioError):
            self.s.forge_redo(self.pid, a["id"], {"colour": 1})
        r = self.s.forge_redo(self.pid, a["id"], {"edits": {"outline": 1}})
        r = self.s.forge_redo(self.pid, a["id"], {"edits": {"outline": None}})
        self.assertEqual(r["procedural"]["edits"], {})

    def test_review_inbox_and_redo_round(self):
        a = self.s.procedural(self.pid, "fireball", {}, "Fire 3")
        self.s.request_review(self.pid, [a["id"]], "check")
        q = [x for x in self.s.review_queue(self.pid) if x.get("asset_id") == a["id"]]
        self.assertEqual(q[0]["status"], "awaiting_review")
        res = {}
        t = threading.Thread(target=lambda: res.update(self.s.wait_for_review(self.pid, assets=[a["id"]], timeout=20, poll=0.05)))
        t.start()
        import time
        time.sleep(0.5)                                  # let the waiter take its snapshot first
        self.s.ws.set_decision(self.pid, a["id"], "rejected", "too dark")   # the person decides
        t.join(10)
        self.assertEqual(res["decided"][0]["status"], "rejected")
        self.assertEqual(res["decided"][0]["review"]["note"], "too dark")
        rej = [x for x in self.s.review_queue(self.pid, "rejected") if x.get("asset_id") == a["id"]]
        self.assertEqual(rej[0]["suggested_next"], "forge_redo")
        r = self.s.forge_redo(self.pid, a["id"], {"edits": {"brightness": 1.3}}, note="too dark")
        self.assertEqual(r["review"]["round"], 2)
        self.assertEqual(r["review"]["last_rework"]["note"], "too dark")
        self.assertEqual([x["status"] for x in self.s.review_queue(self.pid) if x.get("asset_id") == a["id"]], ["awaiting_review"])
        self.assertTrue(self.s.wait_for_review(self.pid, assets=[a["id"]], timeout=0.2, poll=0.05)["timed_out"])


class McpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_workspace()
        cls.s = studio(cls.tmp)
        from artstudio.server.app import make_server, publish_server_info
        cls.srv = make_server(cls.s, "127.0.0.1", 0)
        cls.info = publish_server_info(cls.s, cls.srv)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        from artstudio.mcp.launch import StudioClient
        from artstudio.mcp.server import Server
        cls.client = StudioClient()
        cls.out = io.BytesIO()
        cls.mcp = Server(cls.client, out=cls.out)
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cleanup(cls.tmp)

    def rpc(self, method, params=None):
        type(self).n += 1
        start = self.out.tell()
        self.mcp._dispatch({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        self.out.seek(start)
        msg = json.loads(self.out.readline())
        self.out.seek(0, 2)
        self.assertEqual(msg["id"], self.n)
        return msg

    def tool(self, _tool, **args):
        r = self.rpc("tools/call", {"name": _tool, "arguments": args})["result"]
        texts = [c["text"] for c in r["content"] if c["type"] == "text"]
        imgs = [c for c in r["content"] if c["type"] == "image"]
        try:
            body = json.loads(texts[-1])
        except ValueError:
            body = texts[-1]
        return r["isError"], body, imgs

    def test_handshake_and_tool_table(self):
        r = self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})["result"]
        self.assertEqual(r["protocolVersion"], "2025-03-26")
        self.assertIn("tools", r["capabilities"])
        tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        for name in ("studio_guide", "studio_open_ui", "forge_redo", "forge_preview", "char3d_run", "review_queue",
                     "wait_for_review", "submit_for_review", "asset_versions", "motion_generate_action", "job_status"):
            self.assertIn(name, tools)
        for human in ("char3d_review", "asset_decide", "source_apply_template", "motion_pick_reference"):
            self.assertNotIn(human, tools)
        self.assertNotIn("confirm", tools["assets_migrate_links"]["inputSchema"]["properties"])
        self.assertEqual(set(tools), {o.name for o in ops.OPS if o.mcp and not o.human_only})
        self.assertIn("error", self.rpc("nope/method"))
        self.assertEqual(len(self.rpc("prompts/list")["result"]["prompts"]), 3)
        p = self.rpc("prompts/get", {"name": "forge_batch", "arguments": {"request": "6 potions"}})["result"]
        self.assertIn("6 potions", p["messages"][0]["content"]["text"])

    def test_guide_and_ui(self):
        e, body, _ = self.tool("studio_guide", topic="forge")
        self.assertFalse(e)
        self.assertIn("forge_redo", body)
        e, body, _ = self.tool("studio_open_ui", page="review")
        self.assertEqual(body["url"], self.info["url"] + "#/review")

    def test_forge_flow_with_images_and_human_guard(self):
        e, p, _ = self.tool("project_create", name="Agent")
        self.assertFalse(e, p)
        e, body, imgs = self.tool("forge_preview", builder="fireball", edits={"hue": 90})
        self.assertFalse(e, body)
        self.assertEqual((body["frames"], len(imgs), imgs[0]["mimeType"]), (8, 1, "image/png"))
        e, a, imgs = self.tool("forge_create", project=p["id"], builder="fireball", preview=True)
        self.assertEqual(len(imgs), 1)
        e, r, _ = self.tool("forge_redo", project=p["id"], asset=a["id"], patch={"edits": {"glow": 1}}, note="glow")
        self.assertFalse(e, r)
        self.assertEqual((r["id"], r["redo"]["kept_as_version"]), (a["id"], 2))
        e, v, _ = self.tool("asset_versions", project=p["id"], asset=a["id"])
        self.assertEqual(v["versions"][0]["note"], "before redo: glow")
        e, body, _ = self.tool("assets_migrate_links", project=p["id"], confirm=True)
        self.assertTrue(e)
        self.assertIn("human_only", body)
        e, body, _ = self.tool("char3d_review", project=p["id"])
        self.assertTrue(e)
        e, body, _ = self.tool("forge_redo", project=p["id"], asset="missing-1")
        self.assertTrue(e)                         # missing patch → error text, not a crash

    def test_agent_channel_needs_token(self):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.info["url"] + "api/agent/ops/project_list", data=b"{}", method="POST",
                                     headers={"Authorization": "Bearer wrong"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(e.exception.code, 401)
        req = urllib.request.Request(self.info["url"] + "api/agent/ops/project_list", data=b"{}", method="POST",
                                     headers={"Authorization": "Bearer " + self.info["agent_token"], "Origin": "http://evil"})
        with self.assertRaises(urllib.error.HTTPError) as e:         # never from a browser page
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(e.exception.code, 401)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.home = temp_workspace()
        self.env = {k: os.environ.get(k) for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR")}
        os.environ["CODEX_HOME"] = str(self.home / ".codex")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.home)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cleanup(self.home)

    def test_install_uninstall_keeps_other_entries(self):
        from artstudio.mcp import SERVER_NAME, install
        (self.home / ".codex").mkdir()
        toml = self.home / ".codex" / "config.toml"
        toml.write_text('model = "x"\n\n[mcp_servers.other]\ncommand = "o"\n', encoding="utf-8")
        (self.home / ".claude.json").write_text(json.dumps({"numStartups": 2, "mcpServers": {"x": {"command": "y"}}}),
                                                encoding="utf-8")
        spec = install.server_spec()
        install.codex_install(spec)
        install.codex_install(spec)                 # idempotent
        install.claude_install(spec, use_cli=False)
        text = toml.read_text(encoding="utf-8")
        self.assertEqual(text.count(f"[mcp_servers.{SERVER_NAME}]"), 1)
        self.assertIn("[mcp_servers.other]", text)
        self.assertIn("tool_timeout_sec", text)
        cj = json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))
        self.assertEqual(set(cj["mcpServers"]), {"x", SERVER_NAME})
        self.assertEqual(cj["mcpServers"][SERVER_NAME]["args"][-3:], ["-m", "artstudio.mcp", "serve"])
        self.assertEqual(cj["numStartups"], 2)
        self.assertTrue(install.codex_uninstall()["removed"])
        self.assertTrue(install.claude_uninstall(use_cli=False)["removed"])
        self.assertNotIn(SERVER_NAME, toml.read_text(encoding="utf-8"))
        self.assertIn("[mcp_servers.other]", toml.read_text(encoding="utf-8"))
        self.assertEqual(set(json.loads((self.home / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]), {"x"})

    def test_project_mcp_json(self):
        root = Path(__file__).resolve().parents[1]
        d = json.loads((root / ".mcp.json").read_text(encoding="utf-8"))
        self.assertIn("artstudio.mcp", d["mcpServers"]["ai-game-art-studio"]["args"])


class ReviewUiDataTests(unittest.TestCase):
    """Data the P4 review UI reads: queue previews, gate rework map, board, job actor."""

    def test_queue_board_and_actor(self):
        tmp = temp_workspace()
        try:
            s = studio(tmp)
            from seed_review_demo import seed
            info = seed(s)
            pid, cid = info["project"], info["character"]
            q = s.review_queue(pid)
            gates = [x for x in q if x["kind"] == "char3d"]
            self.assertEqual(len(gates), 4)
            self.assertEqual(len(gates[0]["preview"]), 4)                       # one frame per direction
            self.assertTrue(all((s.char3d.root(pid, cid) / r).is_file() for r in gates[0]["preview"]))
            self.assertEqual(gates[0]["name"], "Witch (test fixture)")
            assets = [x for x in q if x["kind"] == "asset"]
            self.assertTrue(all(x["thumb"] for x in assets))
            g = s.char3d.review_get(pid, cid, "g3_cast")
            self.assertEqual(g["rework"]["silhouette"]["node"], "anim_cast")
            board = ops.call(s, "char3d_list", {"project": pid})["characters"]
            self.assertEqual(board[0]["character_id"], cid)
            self.assertEqual({n["id"]: n["status"] for n in board[0]["nodes"]}["g3_cast"], "awaiting_review")
            self.assertIn("clients", ops.call(s, "mcp_status", {}))
            from artstudio.jobs import ACTOR
            self.assertEqual(s.jobs.submit("procedural", {"builder": "potion"}, project_id=pid)["by"], "human")
            tok = ACTOR.set("agent")
            try:
                self.assertEqual(s.jobs.submit("procedural", {"builder": "potion"}, project_id=pid)["by"], "agent")
            finally:
                ACTOR.reset(tok)
            r = ops.call(s, "char3d_review", {"project": pid, "character": cid, "gate": "g3_idle", "decision": "approved"}, human=True)
            if r.get("job"):
                self.assertEqual(s.jobs.get(r["job"]["id"])["by"], "studio")
        finally:
            cleanup(tmp)


if __name__ == "__main__":
    unittest.main()
