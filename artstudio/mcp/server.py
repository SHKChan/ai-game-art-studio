"""MCP stdio server: JSON-RPC 2.0, one JSON message per line (stdlib only)."""
from __future__ import annotations

import json
import logging
import sys
import threading
import webbrowser

from .. import __version__
from . import SERVER_NAME
from .launch import StudioCallError, StudioClient, StudioUnavailable

log = logging.getLogger("artstudio.mcp")
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
LOCAL = ("studio_guide", "studio_open_ui")       # answered here; the rest go to the running studio
INSTRUCTIONS = ("AI Game Art Studio runs on this computer: 3D character pipeline with human review gates, Pixel Forge "
                "procedural pixel art (with redo + versions), Motion Studio 2D actions, asset manager. Call studio_guide "
                "first. The studio starts by itself on the first call; humans review in its UI (studio_open_ui).")

_TYPES = {"str": {"type": "string"}, "int": {"type": "integer"}, "bool": {"type": "boolean"},
          "list": {"type": "array", "items": {"type": "string"}},
          "path": {"type": "string", "description": "absolute file path on this computer"}}


def tool_defs() -> list[dict]:
    from ..ops import OPS
    out = []
    for op in OPS:
        if not op.mcp or op.human_only:
            continue
        props, req = {}, []
        for p in op.params:
            if p.human_only:
                continue
            sch = dict(_TYPES.get(p.type, {}))     # json → any JSON value
            desc = " ".join(x for x in (sch.pop("description", ""), p.help, "(JSON value)" if p.type == "json" else "") if x)
            if desc:
                sch["description"] = desc
            if p.choices:
                sch["enum"] = list(p.choices)
            if p.default not in (None, ""):
                sch["default"] = p.default
            props[p.name] = sch
            if p.required:
                req.append(p.name)
        out.append({"name": op.name, "description": op.summary + f"  (CLI: artstudio {' '.join(op.cli)})",
                    "inputSchema": {"type": "object", "properties": props, "required": req}})
    return out


PROMPTS = {
    "new_character_3d": {
        "description": "Take a concept image through the 3D character pipeline up to the next human gate.",
        "arguments": [{"name": "concept", "description": "concept image path", "required": True},
                      {"name": "name", "description": "character name", "required": True},
                      {"name": "project", "description": "project id (created if omitted)"}],
        "text": ("Use the AI Game Art Studio tools. Read studio_guide topic=char3d first. Create (or reuse) the project "
                 "{project}, run char3d_create for '{name}' with concept {concept}, make the clean four-view sheet + "
                 "weapon image and char3d_submit them, char3d_run, then tell me the studio address (studio_open_ui "
                 "page=review) and wait_for_review. On a rework apply suggested_rerun and continue until G4 is approved."),
    },
    "forge_batch": {
        "description": "Generate a batch of Pixel Forge assets and put them in the review inbox.",
        "arguments": [{"name": "request", "description": "what to make, e.g. '12 fire skill icons, 48 px'", "required": True},
                      {"name": "project", "description": "project id"}],
        "text": ("Use the AI Game Art Studio tools. Read studio_guide topic=forge. Request: {request}. Project: {project}. "
                 "Find builders (forge_builders), check with forge_preview before saving, forge_create the set, "
                 "submit_for_review them with a short note, give me the review address, then wait_for_review and "
                 "forge_redo every rework using the reviewer's note."),
    },
    "rework_from_review": {
        "description": "Work through every rework (rejected gate or asset) in the review inbox.",
        "arguments": [{"name": "project", "description": "limit to one project"}],
        "text": ("Use the AI Game Art Studio tools. review_queue status=rejected (project {project}). For each item: 3D "
                 "gates → apply suggested_rerun (char3d_rerun / char3d_set_profile); assets → forge_redo with a patch "
                 "that answers the note (motion actions → motion_rerun_action). Then wait_for_review for the results."),
    },
}


class Server:
    def __init__(self, client: StudioClient | None = None, out=None):
        self.client = client
        self.out = out or sys.stdout.buffer
        self.wlock = threading.Lock()
        self.announced = False

    # ---------- transport
    def send(self, msg: dict) -> None:
        data = (json.dumps(msg, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self.wlock:
            self.out.write(data)
            self.out.flush()

    def handle_line(self, line: bytes) -> None:
        line = line.strip()
        if not line:
            return
        try:
            msg = json.loads(line.decode("utf-8"))
        except ValueError:
            return self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        for m in (msg if isinstance(msg, list) else [msg]):
            if m.get("method") == "tools/call" and "id" in m:   # may block (jobs, reviews): answer from a thread
                threading.Thread(target=self._dispatch, args=(m,), daemon=True).start()
            else:
                self._dispatch(m)

    def _dispatch(self, m: dict) -> None:
        mid, method = m.get("id"), m.get("method")
        if mid is None:          # notification (initialized, cancelled ...): nothing to answer
            return
        try:
            res = self.handle(method, m.get("params") or {})
            self.send({"jsonrpc": "2.0", "id": mid, "result": res})
        except KeyError as e:
            self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601 if str(e) == repr(method) else -32602,
                                                               "message": f"unknown {e}"}})
        except Exception as e:  # noqa: BLE001
            log.exception("mcp request failed")
            self.send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}})

    # ---------- methods
    def handle(self, method: str, params: dict):
        if method == "initialize":
            v = params.get("protocolVersion")
            return {"protocolVersion": v if v in PROTOCOLS else PROTOCOLS[0],
                    "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "title": "AI Game Art Studio", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": tool_defs()}
        if method == "tools/call":
            return self.call_tool(params.get("name"), params.get("arguments") or {})
        if method == "prompts/list":
            return {"prompts": [{"name": k, "description": v["description"], "arguments": v["arguments"]}
                                for k, v in PROMPTS.items()]}
        if method == "prompts/get":
            p = PROMPTS[params.get("name")]
            args = {a["name"]: (params.get("arguments") or {}).get(a["name"]) or "(choose one)" for a in p["arguments"]}
            return {"description": p["description"],
                    "messages": [{"role": "user", "content": {"type": "text", "text": p["text"].format(**args)}}]}
        if method in ("resources/list", "resources/templates/list"):
            return {"resources": []} if method == "resources/list" else {"resourceTemplates": []}
        raise KeyError(method)

    def _client(self) -> StudioClient:
        if self.client is None:
            self.client = StudioClient()
        return self.client

    def call_tool(self, name: str, args: dict) -> dict:
        from ..ops import BY_NAME, guide
        op = BY_NAME.get(name)
        if not op or not op.mcp or op.human_only:
            return _error(f"Unknown tool {name}")
        try:
            if name == "studio_guide":
                return _result(guide(args.get("topic")))
            c = self._client()
            if name == "studio_open_ui":
                info = c.ensure()
                url = info["url"] + (f"#/{args['page']}" if args.get("page") else "")
                opened = bool(args.get("open")) and webbrowser.open(url)
                return _result({"url": url, "started_now": c.started_now, "opened_browser": opened,
                                "version": info.get("version"), "workspace": info.get("workspace")})
            timeout = 600.0
            if name == "wait_for_review":
                timeout = min(int(args.get("timeout") or 300), 3600) + 60
            elif name == "job_status":
                timeout = min(int(args.get("wait") or 0), 600) + 60
            res = c.call(name, args, timeout=timeout)
            note = None
            if c.started_now and not self.announced:
                self.announced = True
                note = f"Started the studio at {c.info()['url']} — reviews happen there."
            return _result(res, note)
        except StudioCallError as e:
            return _error(f"{e} [{e.code}]")
        except StudioUnavailable as e:
            return _error(str(e))
        except OSError as e:
            return _error(f"studio not reachable: {e}")


def _split_images(res):
    images = []
    if isinstance(res, dict) and isinstance(res.get("images"), list):
        res = dict(res)
        for i, u in enumerate(res.pop("images")):
            if isinstance(u, str) and u.startswith("data:image/") and ";base64," in u:
                head, data = u.split(";base64,", 1)
                images.append({"type": "image", "data": data, "mimeType": head[5:]})
        res["images_attached"] = len(images)
    return res, images


def _result(res, note: str | None = None) -> dict:
    res, images = _split_images(res)
    content = ([{"type": "text", "text": note}] if note else [])
    if isinstance(res, dict) and set(res) <= {"text", "topic", "topics"} and "text" in res:
        content.append({"type": "text", "text": res["text"] + ("\n\ntopics: " + ", ".join(res["topics"]) if res.get("topics") else "")})
    else:
        content.append({"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=1, default=str)})
    return {"content": content + images, "isError": False}


def _error(msg: str) -> dict:
    return {"content": [{"type": "text", "text": "error: " + msg}], "isError": True}


def serve(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m artstudio.mcp")
    ap.add_argument("--config", help="studio.config.json path")
    a = ap.parse_args(argv or [])
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    srv = Server(StudioClient(a.config) if a.config else None)
    for line in sys.stdin.buffer:
        srv.handle_line(line)
    return 0
