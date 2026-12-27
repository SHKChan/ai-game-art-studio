"""The easy AI page: ComfyUI and TripoSR for people who never want to see a node graph.

* ``easy_setup``   one job: install ComfyUI and/or TripoSR, start, download a model that fits this graphics card, connect the studio
* ``easy_draw``    kind + look + one sentence (Chinese or English) → 1–4 pictures; steps, sampler, size, LoRA are chosen here
* ``easy_keep``    a picture becomes a game asset: cut out, sized, limited colours; or a Motion Studio character
* ``explain``      an error → what happened in plain words, and buttons that fix it

Pictures live in ``projects/<pid>/easy/`` (``index.json`` + PNG files) until they are kept or deleted.
"""
from __future__ import annotations

import base64
import io
import random
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from . import easy_words as words
from .animation import create_animation_asset
from .codex_cli import CodexError
from .processing.frames import _flood_from_border, apply_palette, detect_background, median_cut_palette, remove_background
from .providers.base import GenerationError, GenerationRequest, JobContext
from .qa import check_asset
from .util import StudioError, check_id, new_id, now, read_json, safe_join, write_json

QUALITY = {"quick": (14, "Quick", "快速"), "normal": (24, "Standard", "标准"), "fine": (36, "Fine", "精细")}
CHANGE = {"little": 0.35, "medium": 0.55, "much": 0.78}
KEEP_MAX = 400
_LOCK = threading.RLock()


# ---------------------------------------------------------------- which settings fit which model
def family(name: str, size_gb: float | None = None) -> str:
    n = name.lower()
    if "flux" in n:
        return "flux"
    if re.search(r"xl|pony|illustrious|noob|animagine", n) or (size_gb or 0) > 5:
        return "sdxl"
    return "sd15"


def tune(model: str, quality: str, shape: str, lists: dict, size_gb: float | None = None, small: bool = False) -> dict:
    """Checkpoint → workflow parameters a beginner never has to know."""
    fam = family(model, size_gb)
    fast = bool(re.search(r"turbo|lightning|lcm|hyper|schnell", model.lower()))
    side = 512 if fam == "sd15" else 1024
    w, h = {"square": (side, side), "tall": (side * 3 // 4, side * 5 // 4), "wide": (side * 5 // 4, side * 3 // 4)}[shape]
    k = 0.75 if small else 1
    w, h = (max(256, round(v * k / 64) * 64) for v in (w, h))
    steps = QUALITY[quality][0]
    p = {"checkpoint": model, "width": w, "height": h, "steps": max(4, steps // 4) if fast else steps,
         "cfg": 1.0 if fam == "flux" else 1.8 if fast else 7.0 if fam == "sd15" else 6.0}
    if not fast and fam != "flux" and "dpmpp_2m" in lists.get("samplers", []) and "karras" in lists.get("schedulers", []):
        p.update(sampler_name="dpmpp_2m", scheduler="karras")
    return p


# ---------------------------------------------------------------- cut out + pixel look
def _surface(im: np.ndarray, band: int):
    """Background painted by a model is never quite flat: fit a gentle colour surface to the border and follow it."""
    h, w = im.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    x, y = xx / max(1, w - 1) * 2 - 1, yy / max(1, h - 1) * 2 - 1
    A = np.stack([np.ones_like(x), x, y, x * x, y * y, x * y], -1)
    m = np.zeros((h, w), bool)
    m[:band] = m[-band:] = True
    m[:, :band] = m[:, -band:] = True
    a, c = A[m], im[m].astype(np.float64)
    keep = np.linalg.norm(c - np.median(c, 0), axis=1) < 70
    for _ in range(4):
        if keep.sum() < 40:
            return None, 0.0
        sol, *_ = np.linalg.lstsq(a[keep], c[keep], rcond=None)
        err = np.linalg.norm(a @ sol - c, axis=1)
        keep = err < max(10, 2.2 * np.median(err[keep]))
    return A @ sol, float(keep.mean())


def cut_out(im: Image.Image) -> tuple[Image.Image, str]:
    """(picture, "clean" | "rough" | "failed"). Failed returns the picture unchanged."""
    im = im.convert("RGBA")
    kind = detect_background(im)["kind"]
    if kind == "transparent":
        return im, "clean"
    if kind == "checker":
        return remove_background(im, mode="hd", method="auto")[0], "clean"
    k = min(1.0, 384 / max(im.size))
    small = im.resize((max(8, round(im.width * k)), max(8, round(im.height * k))), Image.BOX) if k < 1 else im
    s = np.asarray(small)[..., :3].astype(np.float32)
    surf, share = _surface(s, max(2, min(s.shape[:2]) // 40))
    if surf is None or share < 0.35:
        return im, "failed"
    tol = 26.0
    reach = _flood_from_border(np.linalg.norm(s - surf, axis=2) < tol)
    solid = ~reach
    if not 0.01 < solid.mean() < 0.97:
        return im, "failed"
    from .processing.sheet import label
    lab, n = label(solid)
    if n > 1:           # crumbs of the background, not the subject
        area = np.bincount(lab.ravel(), minlength=n + 1)
        area[0] = 0
        solid = np.isin(lab, np.nonzero(area >= max(6, area.max() * 0.01))[0]) & (lab > 0)
    full = np.asarray(im)
    H, W = full.shape[:2]
    big = np.asarray(Image.fromarray((solid * 255).astype(np.uint8)).resize((W, H), Image.BILINEAR)).astype(np.float32) / 255
    bg = np.stack([np.asarray(Image.fromarray(surf[..., i].astype(np.float32)).resize((W, H), Image.BILINEAR)) for i in range(3)], -1)
    dist = np.linalg.norm(full[..., :3].astype(np.float32) - bg, axis=2)
    alpha = np.where(big > 0.98, 1.0, np.where(big < 0.02, 0.0, np.clip((dist - tol * .6) / tol, 0, 1)))
    a = np.where(alpha > 0, alpha, 1)[..., None]
    rgb = np.clip((full[..., :3] - bg * (1 - a)) / a, 0, 255)
    out = np.concatenate([np.where(alpha[..., None] > 0, rgb, 0), alpha[..., None] * full[..., 3:4]], -1).round().astype(np.uint8)
    edge = np.concatenate([solid[0], solid[-1], solid[:, 0], solid[:, -1]]).mean()
    return Image.fromarray(out, "RGBA"), "rough" if share < 0.7 or edge > 0.12 else "clean"


def to_pixels(im: Image.Image, height: int, colors: int = 32) -> Image.Image:
    """A large picture as a sprite of `height` px: the middle colour of every block (keeps edges hard), then few colours."""
    b = im.getchannel("A").getbbox()
    im = im.crop(b) if b else im
    w, h = max(1, round(im.width * height / im.height)), height
    s = 6
    a = np.asarray(im.convert("RGBa").resize((w * s, h * s), Image.BOX if im.height >= h * s else Image.BICUBIC).convert("RGBA")).reshape(h, s, w, s, 4)
    a = a.transpose(0, 2, 1, 3, 4).reshape(h, w, s * s, 4)
    on = (a[..., 3] > 127).mean(-1) >= 0.5
    lum = a[..., :3].astype(np.float32) @ np.array([.299, .587, .114], np.float32)
    lum = np.where(a[..., 3] > 127, lum, np.nan)
    pick = np.zeros((h, w), int)
    good = ~np.isnan(lum).all(-1)
    med = np.nanmedian(np.where(good[..., None], lum, 0), axis=-1)
    pick = np.nanargmin(np.where(good[..., None], np.abs(lum - med[..., None]), 0), axis=-1)
    rgb = np.take_along_axis(a[..., :3], pick[..., None, None], axis=2)[:, :, 0]
    out = np.concatenate([rgb, np.where(on, 255, 0)[..., None]], -1).astype(np.uint8)
    out[~on] = 0
    r = Image.fromarray(out, "RGBA")
    return apply_palette(r, median_cut_palette([r], colors)) if colors and on.any() else r


# ---------------------------------------------------------------- errors in plain words
def _x(title, title_zh, text, text_zh, *fixes):
    return {"title": title, "title_zh": title_zh, "text": text, "text_zh": text_zh, "fixes": list(fixes)}


RULES = [
    (r"out of memory|outofmemory|allocation on device|cuda oom|not enough memory", ("oom",), _x(
        "The graphics card ran out of memory", "显卡内存不够了", "The picture was too big for this card, or another program (a game, a browser) uses it.",
        "这张图对你的显卡来说太大了，或者其他程序（游戏、浏览器）占用了显卡。", "smaller", "lowvram")),
    (r"torch not compiled with cuda|no kernel image|cannot use the|nvidia driver|cuda error", ("no_cuda",), _x(
        "The graphics card cannot be used", "显卡用不起来", "Usually the graphics driver is too old for the installed version.", "多半是显卡驱动太旧，和安装的版本对不上。先更新显卡驱动，再点“修复安装”。", "repair")),
    (r"", ("missing_models",), _x("There is no model yet", "还没有“画笔”（模型）", "The program is there, but it needs a model to draw with.", "程序已经装好了，但还需要下载一个模型才能画图。", "get_model")),
    (r"", ("provider_unavailable", "unreachable", "comfy_missing"), _x(
        "The drawing program is not running", "画图程序没有运行", "ComfyUI does not answer.", "ComfyUI 没有响应，可能还没启动，或刚被关掉。", "start", "setup")),
    (r"", ("comfy_crashed",), _x("The drawing program closed itself", "画图程序启动后就退出了", "Often an update or an add-on broke it; repairing the installation helps in most cases.",
                                 "多半是更新或扩展损坏了，“修复安装”通常可以解决。", "repair", "log")),
    (r"", ("disk_full",), _x("The disk is full", "硬盘空间不够", "Free some space, or choose another drive for the installation.", "清理一些空间，或者换一个安装位置。", "place")),
    (r"huggingface|hf-mirror", ("download_failed",), _x("The model could not be downloaded", "模型下载失败", "Hugging Face, where the models are, is slow or blocked in some networks. The download continues where it stopped.",
                                                "存放模型的 Hugging Face 在部分网络下很慢或打不开。可以换镜像站再试，会从断点继续。", "retry", "mirror")),
    (r"", ("download_failed",), _x("The download stopped", "下载中断了", "The connection was lost. Trying again continues where it stopped.", "网络断了。再试一次会从断点继续。", "retry", "network")),
    (r"timed? ?out|no end after", ("timeout",), _x("It took too long", "时间太久，已停止", "Without a fitting graphics card a picture can take many minutes. Use “Quick”, or connect an online service.", "没有合适的显卡时，一张图可能要很多分钟。可以选“快速”，或接入在线服务。", "smaller", "connect")),
    (r"", ("install_failed",), _x("A step of the installation failed", "安装中有一步没成功", "Installing again continues where it stopped. If the same step fails again, the log shows why.", "再点一次会从中断处继续。如果同一步又失败，日志里有原因。", "repair", "log")),
    (r"", ("daily_limit",), _x("Your daily limit is reached", "到了你设置的每日上限", "You can raise it in AI flow.", "可以在「AI 流程」里调高。", "limits")),
    (r"", ("auth_failed", "missing_key"), _x("The key was refused", "密钥不对或已失效", "Check the key of this connection.", "请检查这个接口的密钥。", "connect")),
    (r"", ("rate_limited",), _x("The service is busy", "对方服务太忙", "Wait a minute and try again.", "等一分钟再试。", "retry")),
    (r"", ("triposr_missing",), _x("TripoSR is not installed yet", "还没有装 TripoSR", "It turns pictures into 3D shapes.", "它负责把图片变成 3D 模型，装一次就行。", "setup3d")),
    (r"empty after removing the background", (), _x("Nothing was left after cutting out", "抠图后什么都没剩下", "Use a picture with one clear object on a plain background.", "请换一张主体清楚、背景干净的图。")),
]
FALLBACK = _x("That did not work", "这次没成功", "Try again; if it happens again, the details below help to find the cause.", "可以再试一次。如果反复出现，下面的详细信息有助于找到原因。", "retry", "log")


def explain(code: str | None, text: str = "", details=None) -> dict:
    blob = f"{text} {details or ''}".lower()
    for rx, codes, res in RULES:
        if rx and re.search(rx, blob) and (not codes or code in codes or codes[0] in ("oom", "no_cuda", "timeout")):
            return dict(res)
    for rx, codes, res in RULES:
        if not rx and code in codes:
            return dict(res)
    return dict(FALLBACK)


class _Part(JobContext):
    """A slice of a job's progress bar for one of its steps."""

    def __init__(self, ctx: JobContext, lo: float, hi: float, prefix: str = ""):
        self._ctx = ctx
        super().__init__(lambda p, m: ctx.progress(lo + (hi - lo) * p, prefix + m))
        self.cancel_event, self.job_id, self.trace, self.live = ctx.cancel_event, ctx.job_id, ctx.trace, ctx.live


class EasyMixin:
    """Mixed into Studio."""

    # ---------------------------------------------------------------- what is there
    def easy_kit(self, gpu: dict) -> dict:
        """Which models to download for this card."""
        v = gpu.get("vram_gb") or 0
        light = {"id": "light", "models": ["sd15"], "name": "Light and fast", "name_zh": "轻快", "text": "Runs on almost every card. 512 px.", "text_zh": "几乎所有显卡都能跑，512 像素。"}
        best = {"id": "best", "models": ["sdxl", "pixel-xl"], "name": "Better pictures", "name_zh": "画质更好", "text": "8 GB of graphics memory or more. 1024 px, with a pixel-art add-on.", "text_zh": "建议 8 GB 以上显存，1024 像素，附带像素风插件。"}
        from .envs.service import CATALOG
        for k in (light, best):
            k["gb"] = round(sum(m["size_gb"] for m in CATALOG if m["id"] in k["models"]), 1)
        return {"options": [light, best], "pick": "best" if v >= 7.5 else "light", "slow": not v}

    def _comfy_models(self, st: dict | None = None) -> dict:
        """Checkpoints + LoRAs: from the running server, else from the folder of the local installation."""
        prov = self.registry.get("comfyui")
        st = st or self.envs.comfy_state()
        sizes = {f["name"].replace("\\", "/"): f["gb"] for f in (st.get("models") or {}).get("checkpoints", [])}
        if st["state"] == "running":
            try:
                m = prov.model_lists()
                return {**m, "sizes": sizes}
            except (GenerationError, StudioError, OSError):
                pass
        loc = st.get("models") or {}
        return {"checkpoints": [f["name"] for f in loc.get("checkpoints", [])], "loras": [f["name"] for f in loc.get("loras", [])], "samplers": [], "schedulers": [], "sizes": sizes}

    def _best_model(self, m: dict, gpu: dict, style: str = "pixel") -> str | None:
        ck = [c for c in m["checkpoints"] if not re.search(r"inpaint|refiner|svd|video", c.lower())] or m["checkpoints"]
        if not ck:
            return None
        big = (gpu.get("vram_gb") or 0) >= 5.5
        return sorted(ck, key=lambda c: (family(c, m["sizes"].get(c.replace("\\", "/"))) == "flux", (family(c, m["sizes"].get(c.replace("\\", "/"))) == "sdxl") != big, ck.index(c)))[0]

    def easy_status(self) -> dict:
        comfy, gpu = self.envs.comfy_state(), self.envs.gpu()
        models = self._comfy_models(comfy)
        ready = comfy["state"] in ("running", "stopped", "starting") and bool(models["checkpoints"])
        need = "install" if comfy["state"] in ("missing", "broken") else "model" if not models["checkpoints"] else None
        painters = [{"id": "comfyui", "name": "This computer (ComfyUI)", "name_zh": "本机（ComfyUI）", "ready": ready, "local": True, "need": need, "state": comfy["state"], "is_mock": comfy["is_mock"],
                     "models": [{"id": c, "family": family(c, models["sizes"].get(c.replace("\\", "/")))} for c in models["checkpoints"]], "model": self._best_model(models, gpu),
                     "pixel_lora": self._pixel_lora(models)}]
        for p in self.registry.describe():
            if p["kind"] == "image_generation" and p["id"] != "comfyui":
                painters.append({"id": p["id"], "name": p["name"], "name_zh": p["name"], "ready": p["status"]["available"], "local": False, "why": p["status"]["reason"], "chinese": p["family"] not in ("comfyui", "a1111")})
        jobs = [j for j in self.jobs.list(80) if j["kind"] == "env_easy_setup"]
        job = {k: jobs[0].get(k) for k in ("id", "status", "progress", "message", "error", "error_code", "error_details", "params", "state", "finished_at")} if jobs else None
        if job and job["status"] == "failed":
            job["why"] = explain(job["error_code"], job["error"] or "", job["error_details"])
        tri = self.envs.tripo_state()
        return {"painters": painters, "kit": self.easy_kit(gpu), "gpu": gpu, "disk": self.envs._disk(), "comfy": {k: comfy[k] for k in ("state", "managed", "url", "version", "is_mock", "local_url")},
                "need_gb": {"comfyui": comfy["need_gb"], "triposr": tri["need_gb"]}, "tripo": {"state": tri["state"]}, "setup": job,
                "found": self.envs.found() if comfy["state"] in ("missing", "broken") else [],
                "kinds": [{k: v for k, v in x.items() if k not in ("sd", "talk")} for x in words.KINDS], "styles": [{k: v for k, v in x.items() if k not in ("sd", "neg")} for x in words.STYLES],
                "qualities": [{"id": k, "name": v[1], "name_zh": v[2]} for k, v in QUALITY.items()]}

    @staticmethod
    def _pixel_lora(m: dict) -> str | None:
        return next((x for x in m.get("loras", []) if "pixel" in x.lower() and "xl" in x.lower()), None)

    # ---------------------------------------------------------------- one-click setup
    def easy_setup(self, goals: list[str], kit: str | None = None) -> dict:
        goals = [g for g in ("draw", "3d") if g in goals]
        if not goals:
            raise StudioError("Choose what to prepare: draw, 3d", code="bad_request")
        opts = {k["id"]: k for k in self.easy_kit(self.envs.gpu())["options"]}
        kit = kit or self.easy_kit(self.envs.gpu())["pick"]
        if kit not in opts:
            raise StudioError(f"Unknown kit {kit}", code="bad_request")
        if any(j["kind"] == "env_easy_setup" and j["status"] in ("queued", "running") for j in self.jobs.list(80)):
            raise StudioError("This install is already running", code="busy")
        return self.jobs.submit("env_easy_setup", {"goals": goals, "models": opts[kit]["models"], "kit": kit}, label="prepare " + " + ".join({"draw": "drawing", "3d": "picture to 3D"}[g] for g in goals))

    def _job_easy_setup(self, p, ctx, budget, job):
        from .envs.service import CATALOG
        steps, comfy = [], self.envs.comfy_state()
        if "draw" in p["goals"]:
            if comfy["state"] in ("missing", "broken"):
                steps.append(("comfyui", 55))
            steps.append(("start", 3))
            steps += [("model:" + m, 6 * next(c["size_gb"] for c in CATALOG if c["id"] == m)) for m in p["models"]]
        if "3d" in p["goals"] and self.envs.tripo_state()["state"] != "ready":
            steps.append(("triposr", 50))
        total, at = sum(w for _, w in steps) or 1, 0.0
        ctx.state.update(steps=[s for s, _ in steps], done=[], now=None)
        for name, w in steps:
            ctx.check_cancel()
            ctx.state["now"] = name
            part = _Part(ctx, at / total, (at + w) / total)
            if name in ("comfyui", "triposr"):
                self.envs.job_install({"component": name}, part)
            elif name == "start":
                part.progress(0, "Starting ComfyUI")
                self.envs.start(wait=240, ctx=part)
            else:
                m = next(c for c in CATALOG if c["id"] == name[6:])
                have = self.envs.models_dir() / m["folder"] / m["file"] if self.envs.comfy_dir() else None
                if have is None:
                    raise GenerationError("ComfyUI runs on another computer: put a model into its models/checkpoints folder there", "missing_models")
                if not have.is_file():
                    self.envs.job_model({"url": self.envs._hf(m["path"]), "folder": m["folder"], "file": m["file"]}, part)
            at += w
            ctx.state["done"] = [*ctx.state["done"], name]
        ctx.state["now"] = None
        if "draw" in p["goals"]:
            self.registry.get("comfyui").object_info(refresh=True)
            self._easy_connect()
        return {"ready": p["goals"]}

    def _easy_connect(self) -> None:
        """Let the other pages use the local ComfyUI too, where the person has not chosen a generator yet."""
        m = self._comfy_models()
        model = self._best_model(m, self.envs.gpu())
        f = self.flow.load()
        if not model or any(p["provider_id"] == "comfyui" for p in f["profiles"]):
            return
        lora = self._pixel_lora(m) if family(model, m["sizes"].get(model)) == "sdxl" else None
        pr = self.flow.save_profile({"name": "This computer / 本机", "provider_id": "comfyui", "workflow_id": None, "params": {"checkpoint": model}, "note": "Made by the easy AI page"})
        self.flow.update({"routes": {k: "profile:" + pr["id"] for k in ("reference", "remix") if not f["routes"].get(k)}})
        del lora

    def easy_fix(self, what: str) -> dict:
        """The buttons under an explained error."""
        from .settings import apply
        if what == "start":
            return self.envs.start(wait=90)
        if what == "lowvram":
            apply(self, {"envs.comfyui_vram": "lowvram"})
            if self.envs.proc is not None and self.envs.proc.poll() is None:
                self.envs.stop()
                time.sleep(1)
                return self.envs.start(wait=120)
            return {"state": "saved"}
        if what == "mirror":
            return {"settings": apply(self, {"envs.hf_endpoint": "https://hf-mirror.com"})["restart_needed"]}
        raise StudioError(f"Unknown fix {what}", code="bad_request")

    # ---------------------------------------------------------------- words
    def easy_translate(self, text: str, ctx=None, ai: bool = False) -> dict:
        """English for the model. ai=True: a connected text AI may translate what the word list does not know."""
        if not words.has_chinese(text):
            return {"text": text.strip(), "unknown": [], "by": None}
        en, unknown = words.translate(text)
        if ai and unknown:
            got = self._ai_translate(text, ctx or JobContext())
            if got:
                return {"text": got[0], "unknown": [], "by": got[1]}
        return {"text": en, "unknown": unknown, "by": "words"}

    def _writer(self) -> tuple[str, str] | None:
        from . import connections
        chats = [c for c in connections.load(self.cfg) if c["type"] == "openai_chat" and c["enabled"]]
        want = self.flow.load()["routes"].get("prompts")
        c = next((c for c in chats if c["id"] == want), chats[0] if chats else None)
        if c:
            return c["id"], c["name"]
        return ("codex", "Codex") if self.registry.get("codex").status().available else None

    def _ai_translate(self, text: str, ctx) -> tuple[str, str] | None:
        w = self._writer()
        if not w:
            return None
        ask = ("Translate this description of a game picture into short plain English for an image generator. Keep every detail, add nothing. "
               f"Answer with the English text only, one line.\n\n{text}")
        try:
            if w[0] == "codex":
                from .codex_cli import exec_text
                r = exec_text(ask, [], codex_bin=self.cfg.codex_bin, timeout=min(120, self.cfg.codex_timeout), cancel_check=ctx.check_cancel)
            else:
                from . import connections
                from .providers.custom import cancellable, chat_text
                c = next(x for x in connections.load(self.cfg) if x["id"] == w[0])
                r = cancellable(lambda: chat_text(c, connections.key_for(c), ask), ctx, c["name"])
        except (GenerationError, StudioError, OSError, CodexError):
            return None
        line = next((x.strip().strip('"`') for x in str(r).splitlines() if x.strip()), "")
        return (line[:600], w[1]) if line and not words.has_chinese(line) else None

    # ---------------------------------------------------------------- pictures
    def _easy_dir(self, pid: str) -> Path:
        self.ws.get_project(pid)
        return self.ws.project_dir(pid) / "easy"

    def easy_list(self, pid: str) -> dict:
        f = self._easy_dir(pid) / "index.json"
        return {"pictures": read_json(f) if f.is_file() else []}

    def _easy_save(self, pid: str, fn):
        with _LOCK:
            d = self._easy_dir(pid)
            d.mkdir(parents=True, exist_ok=True)
            f = d / "index.json"
            lst = fn(read_json(f) if f.is_file() else [])
            write_json(f, lst)
            return lst

    def easy_picture(self, pid: str, pic: str) -> tuple[dict, Path]:
        r = next((x for x in self.easy_list(pid)["pictures"] if x["id"] == check_id(pic, "picture id")), None)
        f = safe_join(self._easy_dir(pid), f"{pic}.png")
        if not r or not f.is_file():
            raise StudioError("This picture is no longer stored", code="gone")
        return r, f

    def easy_delete(self, pid: str, pics: list[str]) -> dict:
        gone = {check_id(p, "picture id") for p in pics}
        self._easy_save(pid, lambda lst: [x for x in lst if x["id"] not in gone])
        for p in gone:
            safe_join(self._easy_dir(pid), f"{p}.png").unlink(missing_ok=True)
        return {"deleted": sorted(gone)}

    def easy_submit(self, pid: str, body: dict) -> dict:
        """Check a drawing order and queue it."""
        self.ws.get_project(pid)
        base = self.easy_picture(pid, body["base"])[0] if body.get("base") else None
        kind, style = body.get("kind") or (base or {}).get("kind") or "item", body.get("style") or (base or {}).get("style") or "pixel"
        if kind not in words.KIND or style not in words.STYLE:
            raise StudioError(f"kind: {list(words.KIND)}, style: {list(words.STYLE)}", code="bad_request")
        text = str(body.get("text") or "").strip()[:1500]
        if not text:
            raise StudioError("Write what to draw", code="no_description")
        q = body.get("quality") or "normal"
        change = body.get("change") or "medium"
        if q not in QUALITY or change not in CHANGE:
            raise StudioError(f"quality: {list(QUALITY)}, change: {list(CHANGE)}", code="bad_request")
        n = max(1, min(4, int(body.get("count") or 1)))
        who = body.get("painter") or self._default_painter()
        if who not in self.registry.providers or who == "procedural":
            raise StudioError(f"Unknown generator {who}", code="bad_request")
        p = {"kind": kind, "style": style, "text": text, "english": str(body.get("english") or "").strip()[:1500] or None, "avoid": str(body.get("avoid") or "").strip()[:500], "quality": q, "count": n,
             "provider_id": who, "model": body.get("model") or None, "base": base["id"] if base else None, "change": change, "small": bool(body.get("small")),
             "seed": int(body["seed"]) if body.get("seed") not in (None, "") else None}
        return self.jobs.submit("easy_draw", p, project_id=pid, budget=n, label=text[:80])

    def _default_painter(self) -> str:
        comfy = self.envs.comfy_state()
        if comfy["state"] in ("running", "stopped", "starting") and self._comfy_models(comfy)["checkpoints"]:
            return "comfyui"
        for p in self.registry.describe():
            if p["kind"] == "image_generation" and p["id"] != "comfyui" and p["status"]["available"]:
                return p["id"]
        return "comfyui"

    def _job_easy_draw(self, p, ctx, budget, job):
        pid, n = job["project_id"], p["count"]
        prov = self.registry.get(p["provider_id"])
        if p["provider_id"] == "comfyui" and not prov.status().available and job.get("by") != "agent" and self.envs.comfy_dir():
            ctx.progress(0.01, "Starting ComfyUI")
            self.envs.start(wait=240, ctx=ctx)
        st = prov.status()
        if not st.available:
            raise GenerationError(f"Provider '{p['provider_id']}' unavailable: {st.reason}", "provider_unavailable")
        sd = prov.family in ("comfyui", "a1111") or prov.grid_reference
        tr = {"text": p["english"] or p["text"], "unknown": [], "by": None}
        if sd:
            ctx.progress(0.02, "Reading your words")
            tr = {"text": p["english"], "unknown": [], "by": "you"} if p["english"] else self.easy_translate(p["text"], ctx, ai=True)
            if not tr["text"]:
                raise GenerationError("None of these words are known. Write it in English, or connect a text AI.", "no_description")
        base, ref = (self.easy_picture(pid, p["base"]) if p.get("base") else (None, None))
        pos, neg = words.prompt(p["kind"], p["style"], tr["text"], sd=sd)
        if base and not sd:
            pos = f"Change the attached picture: {tr['text']}. Keep everything else as it is. {pos}"
        avoid = self.easy_translate(p["avoid"])["text"] if p["avoid"] and sd else p["avoid"]
        neg = ", ".join(x for x in (avoid, neg) if x)
        wf, params = None, {}
        if prov.family == "comfyui":
            m = {**prov.model_lists(refresh=True), "sizes": self._comfy_models()["sizes"] if p["provider_id"] == "comfyui" else {}}
            model = p["model"] or self._best_model(m, self.envs.gpu())
            if not model:
                raise GenerationError("ComfyUI has no model (checkpoint) yet", "missing_models")
            if model not in m["checkpoints"]:
                raise GenerationError(f"The model {model} is not there any more", "missing_models")
            gb = m["sizes"].get(model.replace("\\", "/"))
            params = tune(model, p["quality"], words.KIND[p["kind"]]["shape"], m, gb, p["small"])
            lora = self._pixel_lora(m) if p["style"] == "pixel" and family(model, gb) == "sdxl" else None
            wf = ("sd-image-to-image" if base else "sd-text-to-image") + ("-lora" if lora else "")
            if lora:
                params.update(lora=lora, lora_strength=1.0)
            if base:
                params.pop("width"), params.pop("height")
                params.update(reference_image=str(ref), denoise=CHANGE[p["change"]])
        elif prov.family == "a1111" or prov.grid_reference:
            params = {"steps": QUALITY[p["quality"]][0], **({"denoise": CHANGE[p["change"]]} if base else {})}
        out = self.ws.root / "tmp" / new_id("esy")
        out.mkdir(parents=True, exist_ok=True)
        made, failed = [], None
        rng = random.SystemRandom()
        try:
            for i in range(n):
                ctx.check_cancel()
                for k in ("prompt_id", "client_id", "bound", "submitted_at"):       # each picture is a task of its own
                    ctx.state.pop(k, None)
                seed = p["seed"] + i if p["seed"] is not None else rng.randrange(1, 2 ** 31)
                part = _Part(ctx, 0.03 + 0.97 * i / n, 0.03 + 0.97 * (i + 1) / n, f"{i + 1}/{n} · " if n > 1 else "")
                part.state = ctx.state
                ctx.state.update(picture=i + 1, pictures=n)
                t0 = time.time()
                try:
                    if budget is not None and prov.counts_toward_budget:
                        budget.spend(1)
                    res = self.flow.call(prov, GenerationRequest("image_to_image" if base else "text_to_image", dict(params), pos, neg, [ref] if base and prov.family != "comfyui" else [], seed, wf, out / str(i)), part, pid, "easy")
                except (GenerationError, StudioError) as e:
                    if not made:
                        raise
                    failed = f"{e}"
                    break
                for src in res.images[:1]:
                    made.append(self._easy_add(pid, src, {
                        "kind": p["kind"], "style": p["style"], "text": p["text"], "english": tr["text"] if sd else None, "unknown": tr["unknown"], "prompt": pos, "negative": neg, "seed": seed, "provider": p["provider_id"],
                        "model": params.get("checkpoint") or res.metadata.get("model"), "params": {k: params[k] for k in ("steps", "cfg", "sampler_name", "scheduler", "lora", "denoise", "width", "height") if k in params},
                        "quality": p["quality"], "seconds": round(time.time() - t0, 1), "base": p.get("base"), "change": p["change"] if base else None, "job": job["id"], "is_test_fixture": bool(res.is_test_fixture)}))
            return {"pictures": made, "failed": failed}
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def _easy_add(self, pid: str, src: Path, rec: dict) -> str:
        d = self._easy_dir(pid)
        d.mkdir(parents=True, exist_ok=True)
        i = new_id("pic")
        with Image.open(src) as im:
            size = list(im.size)
            if im.format == "PNG":      # untouched: ComfyUI writes its workflow into the file
                shutil.copyfile(src, d / f"{i}.png")
            else:
                im.convert("RGBA").save(d / f"{i}.png")
        old = []

        def put(lst):
            nonlocal old
            lst = [{"id": i, "at": now(), "size": size, "kept": [], **rec}, *lst]
            old = [x["id"] for x in lst[KEEP_MAX:]]
            return lst[:KEEP_MAX]
        self._easy_save(pid, put)
        for x in old:
            (d / f"{x}.png").unlink(missing_ok=True)
        return i

    def easy_upload(self, pid: str, path: Path, name: str = "") -> str:
        return self._easy_add(pid, path, {"kind": "item", "style": "", "text": name[:80], "english": None, "unknown": [], "seed": None, "provider": "upload", "model": None, "params": {}, "seconds": None, "base": None, "is_test_fixture": False})

    # ---------------------------------------------------------------- picture → asset
    def _finish(self, pid: str, pic: str, cut=None, size: int = 0, colors: int = 32, pixel: bool | None = None):
        r, f = self.easy_picture(pid, pic)
        kind = words.KIND[r["kind"]]
        with Image.open(f) as im:
            im = im.convert("RGBA")
        cut = kind["cut"] if cut is None else bool(cut)
        state = "off"
        if cut:
            im, state = cut_out(im)
            b = im.getchannel("A").getbbox()
            if b:
                im = im.crop(b)
        pixel = r.get("style") == "pixel" if pixel is None else bool(pixel)
        if pixel:
            im = to_pixels(im, max(8, min(512, int(size or 64))), int(colors))
        elif size:
            im = im.convert("RGBa").resize((max(1, round(im.width * size / im.height)), int(size)), Image.LANCZOS).convert("RGBA")
        return r, kind, im, state, pixel

    def easy_preview(self, pid: str, pic: str, **kw) -> dict:
        _, _, im, state, pixel = self._finish(pid, pic, **kw)
        b = io.BytesIO()
        im.save(b, "PNG")
        return {"image": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode(), "size": list(im.size), "cut": state, "pixel": pixel}

    def easy_keep(self, pid: str, pic: str, name: str | None = None, **kw) -> dict:
        r, kind, im, state, pixel = self._finish(pid, pic, **kw)
        fixture = bool(r.get("is_test_fixture"))
        m = 0 if state == "off" else 2 if pixel else max(4, im.height // 40)
        canvas = Image.new("RGBA", (im.width + 2 * m, im.height + 2 * m))
        canvas.paste(im, (m, m))
        w, h = canvas.size
        piv = [w // 2, h - 1 - m]
        a = create_animation_asset(self.ws, pid, (str(name or "").strip() or r["text"] or kind["name"])[:120], [(canvas, 100)], anim_name="still", mode="pixel" if pixel else "hd",
                                   params={"mode": "pixel" if pixel else "hd", "anchor": "source", "padding": 0, "canvas": [w, h], "pivot": piv, "source_pivot": piv},
                                   provider={"id": r["provider"], "kind": "image_generation", "is_test_fixture": fixture, "details": {k: r.get(k) for k in ("model", "params", "seed")}}, origin="fixture" if fixture else "imported" if r["provider"] == "upload" else "generated",
                                   asset_type=kind["type"], prompt={"positive": r.get("prompt") or r["text"], "negative": r.get("negative") or "", "template": "easy"},
                                   tags=[r["kind"], *([r["style"]] if r.get("style") else []), "ai", *(["test-fixture"] if fixture else [])])
        a["easy"] = {"picture": pic, "text": r["text"], "cut": state}
        if state == "off":
            a["animation"]["full_bleed"] = True
        shutil.copyfile(self._easy_dir(pid) / f"{pic}.png", self.ws.asset_dir(pid, a["id"]) / "source" / "picture.png")
        a["source_files"].append({"path": "source/picture.png", "role": "original", "origin": "imported" if r["provider"] == "upload" else "generated"})
        self.ws.save_asset(a)
        check_asset(self.ws, a)
        self._easy_save(pid, lambda lst: [dict(x, kept=[*x.get("kept", []), a["id"]]) if x["id"] == pic else x for x in lst])
        return self.ws.get_asset(pid, a["id"])

    def easy_character(self, pid: str, pic: str, name: str | None = None) -> dict:
        """A character picture becomes the locked reference of a Motion Studio character."""
        r, _, im, _, _ = self._finish(pid, pic, True, 0, 0, False)
        out = self.ws.root / "tmp" / f"{new_id('esc')}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        m = max(8, im.height // 20)
        c = Image.new("RGBA", (im.width + 2 * m, im.height + 2 * m))
        c.paste(im, (m, m))
        c.save(out)
        try:
            ch = self.create_character_from_reference(pid, (str(name or "").strip() or r["text"] or "Character")[:80], out, art_style="pixel" if r.get("style") == "pixel" else "hd", view="side", description=r["text"])
        finally:
            out.unlink(missing_ok=True)
        return {"character_id": ch["id"]}

    # ---------------------------------------------------------------- picture → 3D: a look before the long run
    def easy_check3d(self, pid: str, *, pic: str | None = None, asset: str | None = None) -> dict:
        from .processing.sheet import label
        if pic:
            with Image.open(self.easy_picture(pid, pic)[1]) as f:
                im = f.convert("RGBA")
        elif asset:
            im = Image.fromarray(self.remix_clip(pid, asset).frames[0], "RGBA")
        else:
            raise StudioError("Choose an asset or a picture", code="bad_request")
        low = max(im.size) < 128
        cut, state = cut_out(im)
        a = np.asarray(cut)[..., 3] > 127
        notes = []

        def note(ok, en, zh):
            notes.append({"ok": ok, "text": en, "text_zh": zh})
        if state == "failed" or not a.any():
            note(False, "The background is too busy to remove. Use a picture with a plain background.", "背景太复杂，抠不出主体。请换一张背景干净的图。")
        else:
            note(True, "The object can be cut out.", "主体可以抠出来。")
            k = max(1, max(a.shape) // 256)
            s = a[::k, ::k]
            lab, n = label(s)
            area = np.sort(np.bincount(lab.ravel())[1:])[::-1] if n else np.array([1])
            many = int((area > area[0] * .15).sum())
            note(many == 1, "One object." if many == 1 else f"{many} separate objects: a single one works much better.", "只有一个物体。" if many == 1 else f"有 {many} 个分开的物体，只放一个效果会好很多。")
            edge = max(a[0].mean(), a[-1].mean(), a[:, 0].mean(), a[:, -1].mean())
            note(edge < .04 or asset is not None, "Nothing is cut off." if edge < .04 else "The object touches the edge, so a part of it is missing.", "物体完整，没有被切掉。" if edge < .04 else "物体贴到了图片边缘，缺了一部分。")
            ys, xs = np.nonzero(a)
            thin = a.sum() / ((np.ptp(ys) + 1) * (np.ptp(xs) + 1))
            if thin < .22:
                note(False, "Very thin parts (blades, sticks) often come out broken.", "物体很细（剑刃、棍子之类），细的部分容易断。")
            if low and not asset:
                note(False, "The picture is very small; a larger one gives more detail.", "图片太小，换大一点的图细节更好。")
        t = cut.crop(cut.getchannel("A").getbbox()) if state != "failed" and a.any() else cut.copy()
        t.thumbnail((512, 512), Image.NEAREST if low else Image.LANCZOS)
        b = io.BytesIO()
        t.save(b, "PNG")
        return {"image": "data:image/png;base64," + base64.b64encode(b.getvalue()).decode(), "notes": notes, "ok": state != "failed" and bool(a.any())}
