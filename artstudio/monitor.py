"""Live view of local generation: running jobs with step, speed, time left and preview picture; graphics card; ComfyUI queue."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from collections import deque

from .providers.base import GenerationError
from .envs.service import NT

NODES = {"CheckpointLoaderSimple": ("Loading the model", "正在载入模型"), "UNETLoader": ("Loading the model", "正在载入模型"), "LoraLoader": ("Loading the add-on", "正在载入风格插件"),
         "CLIPTextEncode": ("Reading the words", "正在理解描述"), "KSampler": ("Drawing", "正在画"), "KSamplerAdvanced": ("Drawing", "正在画"), "SamplerCustomAdvanced": ("Drawing", "正在画"),
         "VAEDecode": ("Developing the picture", "正在显影"), "VAEEncode": ("Reading the picture", "正在读取原图"), "LoadImage": ("Reading the picture", "正在读取原图"), "SaveImage": ("Saving", "正在保存")}
STEPS = {"loading model": ("Loading the model", "正在载入模型"), "building the shape": ("Building the shape", "正在构建形状"), "extracting the mesh": ("Making the surface", "正在生成表面")}
QUERY = "utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit"


def _f(v):
    try:
        return round(float(v), 1)
    except ValueError:
        return None


class Monitor:
    def __init__(self, studio):
        self.s, self.lock = studio, threading.Lock()
        self.ring: deque = deque(maxlen=150)
        self._gpu, self._comfy = (0.0, None), (0.0, None)

    def gpu(self) -> dict:
        """Load of the graphics card, at most one reading per 1.5 s (however many pages are open)."""
        with self.lock:
            if time.time() - self._gpu[0] < 1.5:
                return self._gpu[1]
            base, out = self.s.envs.gpu(), {}
            exe = shutil.which("nvidia-smi") if base["name"] else None
            if exe:
                try:
                    r = subprocess.run([exe, f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
                                       **({"creationflags": subprocess.CREATE_NO_WINDOW} if NT else {}))
                    v = [_f(x.strip()) for x in (r.stdout or "").strip().splitlines()[0].split(",")] if r.returncode == 0 and r.stdout.strip() else []
                    if len(v) == 6:
                        out = dict(zip(("load", "used", "total", "temp", "power", "power_max"), v))
                        out.update(used=round((v[1] or 0) / 1024, 1), total=round((v[2] or 0) / 1024, 1))
                except (OSError, subprocess.TimeoutExpired, IndexError):
                    pass
            if out:
                self.ring.append((round(time.time(), 1), out["load"], out["used"]))
            self._gpu = (time.time(), {**base, "live": out or None})
            return self._gpu[1]

    def comfy(self) -> dict:
        with self.lock:
            age = time.time() - self._comfy[0]
            if self._comfy[1] and age < (1.0 if self._comfy[1]["running"] else 5.0):
                return self._comfy[1]
            prov, env = self.s.registry.get("comfyui"), self.s.envs
            st = prov.status()
            out = {"running": st.available, "managed": env.proc is not None and env.proc.poll() is None, "installed": bool(env.comfy_dir()), "url": self.s.cfg.comfyui.url, "version": st.details.get("comfyui_version"),
                   "is_mock": bool(st.details.get("is_mock")), "queue": None, "memory": None}
            if st.available:
                try:
                    q = prov.queue()
                    out["queue"] = {"running": len(q["running"]), "waiting": len(q["pending"])}
                    dev = (prov.http.get("/system_stats").get("devices") or [{}])[0]
                    if dev.get("vram_total"):
                        out["memory"] = {"device": dev.get("name"), "type": dev.get("type"), "total": round(dev["vram_total"] / 2 ** 30, 1), "free": round((dev.get("vram_free") or 0) / 2 ** 30, 1)}
                except GenerationError:
                    pass
            self._comfy = (time.time(), out)
            return out

    def _live(self, jid: str) -> dict:
        ctx = self.s.jobs.ctx.get(jid)
        lv = dict(ctx.live) if ctx else {}
        out = {"preview": lv.get("n", 0) if lv.get("preview") else 0}
        marks = lv.get("marks") or []
        if lv.get("steps"):
            out.update(step=lv["step"], steps=lv["steps"])
            if len(marks) > 1 and marks[-1][1] > marks[0][1]:
                per = (marks[-1][0] - marks[0][0]) / (marks[-1][1] - marks[0][1])
                out.update(per_step=round(per, 2), left=round(per * (lv["steps"] - lv["step"]), 1))
        out["model"] = lv.get("model")
        name = NODES.get((lv.get("nodes") or {}).get(lv.get("node")))
        if name:
            out.update(phase=name[0], phase_zh=name[1])
        return out

    def job(self, j: dict) -> dict:
        out = {k: j.get(k) for k in ("id", "kind", "label", "project_id", "status", "progress", "message", "started_at", "created_at", "finished_at", "error", "error_code", "by")}
        st = j.get("state") or {}
        if j["status"] == "running":
            out.update(self._live(j["id"]))
            if st.get("pictures"):
                out.update(picture=st["picture"], pictures=st["pictures"])
                left = out.get("left")
                if left is not None and out.get("per_step"):        # the pictures still to come
                    out["left"] = round(left + out["per_step"] * out["steps"] * (st["pictures"] - st["picture"]), 1)
            if not out.get("phase"):
                hit = next((v for k, v in STEPS.items() if k in (j.get("message") or "")), None)
                if hit:
                    out.update(phase=hit[0], phase_zh=hit[1])
            if st.get("steps") and j["kind"] == "env_easy_setup":
                out.update(setup={k: st.get(k) for k in ("steps", "done", "now")})
        out["seconds"] = round((j.get("finished_at") or time.time()) - j["started_at"], 1) if j.get("started_at") else None
        return out

    def status(self) -> dict:
        jobs = self.s.jobs.list(60)
        ov = self.s.flow.load()
        done = [j for j in jobs if j["status"] in ("succeeded", "failed", "cancelled")][:8]
        return {"at": time.time(), "gpu": self.gpu(), "history": list(self.ring), "comfy": self.comfy(), "running": [self.job(j) for j in jobs if j["status"] == "running"],
                "waiting": [self.job(j) for j in reversed(jobs) if j["status"] in ("queued", "held")], "done": [self.job(j) for j in done], "paused": bool(getattr(self.s.jobs, "paused", False)),
                "daily_limit": ov["daily_limit"], "tripo": self.s.envs.tripo_state()["state"]}

    def preview(self, jid: str) -> tuple[bytes, str] | None:
        ctx = self.s.jobs.ctx.get(jid)
        p = ctx.live.get("preview") if ctx else None
        return (p[1], p[0]) if p else None
