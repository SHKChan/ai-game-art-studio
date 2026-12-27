"""AI flow control: who generates what, with which settings, under which limits — and a record of what was really sent.

State: ``<workspace>/flow/flow.json``
  hold             off | agent | all — generation jobs wait for a person's go before they call a generator
  daily_limit      max generation calls per day over all generators (0 = no limit); provider_limits per generator
  routes           stage → generator: prompts, reference, actions, frames, remix ("" = ask / the caller decides)
  defaults         processing defaults for new action plans (target_height, palette_size, max_retries)
  rules            text added to every prompt: "*" for all projects plus one entry per project
  profiles         named generator settings (provider + workflow + parameters) to pick or to route to
Ledger: ``<workspace>/flow/usage-YYYY-MM.jsonl`` — one line per generation call.
Traces: ``<workspace>/flow/traces/<job>/<n>.png`` — the raw picture each call returned, rejected attempts included.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path

from PIL import Image

from .util import StudioError, check_id, new_id, now, read_json, slug, write_json

STAGES = ("prompts", "reference", "actions", "frames", "remix")
DEFAULTS = {"hold": "off", "daily_limit": 0, "provider_limits": {}, "routes": {s: "" for s in STAGES},
            "defaults": {"target_height": 64, "palette_size": 32, "max_retries": 2}, "rules": {}, "profiles": [], "agent": {}}
# What agents may do besides making and editing art. Only a person changes these (UI); agents can read them.
AGENT_RIGHTS = {
    "delete": (True, "Move assets, projects and pictures to the trash", "把素材、项目移到回收站（可恢复）"),
    "run": (True, "Start and stop ComfyUI", "启动 / 停止 ComfyUI"),
    "install": (False, "Install ComfyUI / TripoSR and download models (many GB)", "安装 ComfyUI / TripoSR、下载模型（数 GB）"),
    "settings": (False, "Change settings, AI flow, limits and connections; release held jobs", "修改设置、AI 流程、调用上限和接口；放行等待中的任务"),
    "review": (False, "Approve or reject in place of a person", "代替你审核（通过 / 退回）"),
    "purge": (False, "Delete for good (empty the trash, clean up)", "彻底删除（清空回收站、清理空间）"),
}
RULE_KEYS = ("prefix", "suffix", "negative")
AI_KINDS = ("generate", "regenerate_frame", "batch_generate", "batch_actions", "reference_candidates", "remix_ai", "easy_draw")
RANGES = {"target_height": (16, 512), "palette_size": (4, 256), "max_retries": (0, 5)}


def flow_file(ws) -> Path:
    return ws.root / "flow" / "flow.json"


def plan_defaults(ws) -> dict:
    """Processing defaults for a new action plan (used by artstudio.actions)."""
    d = dict(DEFAULTS["defaults"])
    f = flow_file(ws)
    if f.is_file():
        try:
            d.update({k: int(v) for k, v in (read_json(f).get("defaults") or {}).items() if k in d})
        except (OSError, ValueError, TypeError):
            pass
    return d


class FlowControl:
    def __init__(self, studio):
        self.s = studio
        self.lock = threading.RLock()

    # ---------- state
    def load(self) -> dict:
        d = copy.deepcopy(DEFAULTS)
        f = flow_file(self.s.ws)
        if f.is_file():
            try:
                raw = read_json(f)
            except (OSError, ValueError):
                raw = {}
            for k in d:
                if k in raw and isinstance(raw[k], type(d[k])):
                    d[k] = {**d[k], **raw[k]} if isinstance(d[k], dict) else raw[k]
        return d

    def _save(self, d: dict) -> dict:
        write_json(flow_file(self.s.ws), d)
        return d

    def update(self, patch: dict) -> dict:
        with self.lock:
            d = self.load()
            for k, v in (patch or {}).items():
                if k == "hold":
                    if v not in ("off", "agent", "all"):
                        raise StudioError("hold must be off, agent or all", code="bad_request")
                    d[k] = v
                elif k == "agent":
                    from .jobs import ACTOR
                    if ACTOR.get() == "agent":
                        raise StudioError("Agents cannot change what agents may do", code="human_only")
                    for name, on in (v or {}).items():
                        if name not in AGENT_RIGHTS or not isinstance(on, bool):
                            raise StudioError(f"Unknown permission {name}", code="bad_request")
                        d["agent"][name] = on
                elif k == "daily_limit":
                    d[k] = self._count(v, "Daily limit")
                elif k == "provider_limits":
                    d[k] = {str(p): self._count(n, "Limit") for p, n in (v or {}).items() if n not in (None, "", 0, "0")}
                elif k == "routes":
                    for st, target in (v or {}).items():
                        self._check_route(st, target, d)
                        d["routes"][st] = target or ""
                elif k == "defaults":
                    for name, val in (v or {}).items():
                        if name not in RANGES:
                            raise StudioError(f"Unknown default {name}", code="bad_request")
                        lo, hi = RANGES[name]
                        val = self._count(val, name)
                        if not lo <= val <= hi:
                            raise StudioError(f"{name} must be between {lo} and {hi}", code="bad_setting")
                        d["defaults"][name] = val
                elif k == "rules":
                    for scope, r in (v or {}).items():
                        if scope != "*":
                            self.s.ws.get_project(scope)
                        r = {x: str((r or {}).get(x) or "").strip()[:2000] for x in RULE_KEYS}
                        if any(r.values()):
                            d["rules"][scope] = r
                        else:
                            d["rules"].pop(scope, None)
                else:
                    raise StudioError(f"Unknown flow setting {k}", code="bad_request")
            return self._save(d)

    def rights(self) -> dict:
        got = self.load()["agent"]
        return {k: bool(got.get(k, v[0])) for k, v in AGENT_RIGHTS.items()}

    @staticmethod
    def _count(v, name) -> int:
        try:
            v = int(v or 0)
        except (TypeError, ValueError):
            raise StudioError(f"{name} must be a whole number", code="bad_setting") from None
        if v < 0:
            raise StudioError(f"{name} must not be negative", code="bad_setting")
        return v

    def _check_route(self, stage: str, target, d: dict) -> None:
        if stage not in STAGES:
            raise StudioError(f"Unknown stage {stage}", code="bad_request")
        if not target:
            return
        if stage == "prompts":
            from . import connections
            ok = target in ("template", "codex") or any(c["id"] == target and c["type"] == "openai_chat" for c in connections.load(self.s.cfg))
        elif str(target).startswith("profile:"):
            ok = any("profile:" + p["id"] == target for p in d["profiles"])
        else:
            ok = target in self.s.registry.providers
        if not ok:
            raise StudioError(f"Unknown generator {target}", code="bad_request")

    # ---------- profiles
    def save_profile(self, raw: dict) -> dict:
        with self.lock:
            d = self.load()
            name = str(raw.get("name") or "").strip()[:60]
            if not name:
                raise StudioError("Give the profile a name", code="bad_setting")
            pid = str(raw.get("provider_id") or "")
            if pid not in self.s.registry.providers:
                raise StudioError(f"Unknown generator {pid}", code="bad_request")
            params = raw.get("params") or {}
            if not isinstance(params, dict):
                raise StudioError("Parameters must be a JSON object", code="bad_setting")
            p = {"id": check_id(raw["id"]) if raw.get("id") else (slug(name)[:24].strip("-") or "profile") + "-" + new_id()[:4],
                 "name": name, "provider_id": pid, "workflow_id": raw.get("workflow_id") or None,
                 "params": {str(k): v for k, v in params.items() if v not in (None, "")}, "note": str(raw.get("note") or "")[:400],
                 "updated_at": now()}
            if p["workflow_id"]:
                self.s.registry.workflows.get(p["workflow_id"])
            i = next((i for i, x in enumerate(d["profiles"]) if x["id"] == p["id"]), None)
            if i is None:
                d["profiles"].append(p)
            else:
                d["profiles"][i] = p
            self._save(d)
            return p

    def delete_profile(self, pid: str) -> dict:
        with self.lock:
            d = self.load()
            if not any(p["id"] == pid for p in d["profiles"]):
                raise StudioError("Unknown profile", code="bad_request")
            d["profiles"] = [p for p in d["profiles"] if p["id"] != pid]
            for st, t in d["routes"].items():
                if t == "profile:" + pid:
                    d["routes"][st] = ""
            self._save(d)
            return {"deleted": pid}

    def resolve(self, stage: str, provider_id: str | None, workflow_id: str | None = None, params: dict | None = None,
                fallback: str = "codex") -> tuple[str, str | None, dict]:
        """(provider, workflow, params) for a stage. "auto"/empty follows the route; "profile:x" uses that profile.
        Explicit workflow / params win over the profile's."""
        target = provider_id or "auto"
        d = self.load()
        if target == "auto":
            target = d["routes"].get(stage) or fallback
        if target.startswith("profile:"):
            p = next((x for x in d["profiles"] if "profile:" + x["id"] == target), None)
            if not p:
                raise StudioError("This generation profile no longer exists", code="bad_request")
            return p["provider_id"], workflow_id or p.get("workflow_id"), {**p["params"], **(params or {})}
        return target, workflow_id, dict(params or {})

    # ---------- prompts
    def apply_rules(self, pid: str | None, positive: str, negative: str) -> tuple[str, str]:
        rules = self.load()["rules"]
        for scope in ("*", pid):
            r = rules.get(scope) if scope else None
            if r:
                positive = " ".join(x for x in (r.get("prefix"), positive, r.get("suffix")) if x)
                negative = ", ".join(x for x in (negative, r.get("negative")) if x)
        return positive, negative

    # ---------- hold
    def should_hold(self, kind: str, params: dict, by: str) -> bool:
        h = self.load()["hold"]
        if h == "off" or kind not in AI_KINDS or (h == "agent" and by != "agent"):
            return False
        targets = [params.get("provider_id")] if "items" not in params else [i.get("provider_id") for i in params["items"]]
        stage = {"regenerate_frame": "frames", "reference_candidates": "reference", "remix_ai": "remix"}.get(kind, "actions")
        for t in targets:
            try:
                p = self.s.registry.providers.get(self.resolve(stage, t)[0])
            except StudioError:
                p = None
            if p is None or p.counts_toward_budget:
                return True
        return False

    # ---------- ledger + limits
    def _ledger(self, t: float | None = None) -> Path:
        return self.s.ws.root / "flow" / time.strftime("usage-%Y-%m.jsonl", time.localtime(t))

    def _entries(self, months: int = 1) -> list[dict]:
        out = []
        files = sorted((self.s.ws.root / "flow").glob("usage-*.jsonl"))[-months:]
        for f in files:
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out

    def today(self) -> dict:
        day = time.strftime("%Y-%m-%d")
        out: dict = {}
        for e in self._entries():
            if e.get("day") == day and e.get("counts"):
                out[e["provider"]] = out.get(e["provider"], 0) + 1
        return out

    def check_limits(self, provider_id: str) -> None:
        d = self.load()
        lim, plim = d["daily_limit"], d["provider_limits"].get(provider_id, 0)
        if not lim and not plim:
            return
        t = self.today()
        if lim and sum(t.values()) >= lim:
            raise StudioError(f"Daily limit reached ({lim} generation calls); raise it in AI flow", code="daily_limit")
        if plim and t.get(provider_id, 0) >= plim:
            raise StudioError(f"Daily limit reached for {provider_id} ({plim} calls); raise it in AI flow", code="daily_limit")

    def record(self, **e) -> None:
        f = self._ledger()
        with self.lock:
            f.parent.mkdir(parents=True, exist_ok=True)
            with open(f, "a", encoding="utf-8") as h:
                h.write(json.dumps({"at": now(), "day": time.strftime("%Y-%m-%d"), **e}, ensure_ascii=False) + "\n")

    def usage(self, days: int = 14) -> dict:
        keep = {time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400 * i)) for i in range(days)}
        per_day: dict = {d: {} for d in sorted(keep)}
        ok = failed = 0
        for e in self._entries(2):
            if e.get("day") in keep and e.get("counts"):
                per_day[e["day"]][e["provider"]] = per_day[e["day"]].get(e["provider"], 0) + 1
                ok, failed = ok + bool(e.get("ok")), failed + (not e.get("ok"))
        return {"days": [{"day": d, "calls": c} for d, c in per_day.items()], "ok": ok, "failed": failed, "today": self.today()}

    # ---------- the one place that calls a generator
    def call(self, prov, req, ctx, pid: str | None, stage: str):
        """Rules → limits → generate → trace + ledger. Every AI picture of the studio goes through here."""
        if prov.id == "mock":
            return prov.generate(req, ctx)
        req.prompt, req.negative_prompt = self.apply_rules(pid, req.prompt, req.negative_prompt)
        self.check_limits(prov.id)
        t0 = time.time()
        rec = {"at": now(), "stage": stage, "provider": prov.id, "workflow": req.workflow_id, "prompt": req.prompt[:6000],
               "negative": req.negative_prompt[:2000], "params": {k: v for k, v in req.params.items() if not str(k).startswith("_") and k != "sheet_layout"},
               "references": len(req.reference_images), "seed": req.seed, "ok": False}
        trace = getattr(ctx, "trace", None)
        if trace is not None:
            trace.append(rec)
            del trace[:-40]
        try:
            res = prov.generate(req, ctx)
            rec["ok"] = True
            rec["fixture"] = bool(res.is_test_fixture)
            for k in ("model", "params", "usage", "prompt_id"):
                if res.metadata.get(k):
                    rec["used_" + k] = res.metadata[k]
            jid = getattr(ctx, "job_id", None)
            if jid and trace is not None and res.images:
                rec["image"] = self._thumb(jid, len(trace), res.images[0])
            return res
        except Exception as e:
            rec["error"] = str(e)[:500]
            raise
        finally:
            rec["seconds"] = round(time.time() - t0, 1)
            self.record(provider=prov.id, stage=stage, project=pid, job=getattr(ctx, "job_id", None), ok=rec["ok"],
                        seconds=rec["seconds"], counts=bool(prov.counts_toward_budget), fixture=rec.get("fixture", False))

    def _thumb(self, jid: str, n: int, src: Path) -> str | None:
        name = f"{n:02d}-{new_id()[:4]}.png"
        try:
            d = self.trace_dir(jid)
            d.mkdir(parents=True, exist_ok=True)
            with Image.open(src) as im:
                im = im.convert("RGBA")
                im.thumbnail((1024, 1024))
                im.save(d / name)
            return name
        except OSError:
            return None

    def trace_dir(self, jid: str) -> Path:
        return self.s.ws.root / "flow" / "traces" / check_id(jid, "job id")

    def overview(self) -> dict:
        """Everything the AI flow page shows."""
        from . import connections
        d = self.load()
        writers = [{"id": "template", "name": "Built-in template", "name_zh": "内置模板", "available": True},
                   {"id": "codex", "name": "Codex CLI", "name_zh": "Codex CLI",
                    "available": self.s.registry.get("codex").status().available}]
        writers += [{"id": c["id"], "name": c["name"], "name_zh": c["name"], "available": c["enabled"]}
                    for c in connections.load(self.s.cfg) if c["type"] == "openai_chat"]
        return {**d, "writers": writers, "usage": self.usage(), "queue": self.s.jobs.queue_state()}
