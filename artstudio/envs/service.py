"""EnvService — status, install jobs, model downloads and the managed ComfyUI process. See the package docstring."""
from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from urllib import error, request
from urllib.parse import unquote, urlparse

from ..config import save_config_tree
from ..providers.base import Cancelled, GenerationError, JobContext
from ..util import StudioError, now, read_json, safe_join, write_json
from .download import fetch, human

HERE = Path(__file__).resolve().parent
NT = os.name == "nt"
COMFY_REPO, TRIPO_REPO = "comfyanonymous/ComfyUI", "VAST-AI-Research/TripoSR"
COMFY_PY, TRIPO_PY = ">=3.12,<3.15", ">=3.10,<3.12"
TRIPO_PKGS = ["omegaconf==2.3.0", "einops==0.7.0", "transformers==4.35.0", "trimesh==4.0.5", "huggingface-hub<1", "imageio", "imageio-ffmpeg",
              "scikit-image", "numpy<2", "Pillow"]
NEED_GB = {"comfyui": 12, "triposr": 10}
MODEL_EXT = (".safetensors", ".sft", ".gguf")
PICKLE_EXT = (".ckpt", ".pt", ".pth", ".bin")
MODEL_FOLDERS = ("checkpoints", "loras", "vae", "controlnet", "diffusion_models", "text_encoders", "clip_vision", "upscale_models",
                 "embeddings", "background_removal", "geometry_estimation")
# Small starter list. Paths are relative to the Hugging Face address in the settings, so mirrors work.
CATALOG = [
    {"id": "sd15", "name": "Stable Diffusion 1.5 (fp16)", "folder": "checkpoints", "file": "v1-5-pruned-emaonly-fp16.safetensors",
     "path": "Comfy-Org/stable-diffusion-v1-5-archive/resolve/main/v1-5-pruned-emaonly-fp16.safetensors", "size_gb": 2.1, "vram_gb": 4,
     "license": "CreativeML Open RAIL-M", "note": "Light and fast; runs on 4–6 GB cards. Good for a first test.", "note_zh": "体积小、速度快，4–6 GB 显存即可，适合先跑通流程。"},
    {"id": "sdxl", "name": "Stable Diffusion XL 1.0", "folder": "checkpoints", "file": "sd_xl_base_1.0.safetensors",
     "path": "stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors", "size_gb": 6.9, "vram_gb": 8,
     "license": "CreativeML Open RAIL++-M", "note": "Better quality at 1024 px; 6 GB cards need the lowvram mode.", "note_zh": "1024 像素下质量更好；6 GB 显卡需用 lowvram 模式。"},
    {"id": "pixel-xl", "name": "Pixel Art XL (LoRA for SDXL)", "folder": "loras", "file": "pixel-art-xl.safetensors",
     "path": "nerijs/pixel-art-xl/resolve/main/pixel-art-xl.safetensors", "size_gb": 0.2, "vram_gb": 8, "license": "CreativeML Open RAIL-M",
     "note": "Pixel-art style on top of SDXL; use it with the “+ LoRA” workflows.", "note_zh": "给 SDXL 加上像素画风，搭配带“+ LoRA”的工作流使用。"},
]


def default_root() -> Path:
    """A short path on Windows: PyTorch has files that come close to the 260-character limit below it."""
    base = os.environ.get("LOCALAPPDATA") if NT else os.environ.get("XDG_DATA_HOME")
    return Path(base) / "ArtStudioEnvs" if NT and base else (Path(base) if base else Path.home() / ".local" / "share") / "ai-game-art-studio" / "envs"


def _flags() -> dict:
    if NT:
        return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc, grace: float = 8) -> None:
    if proc.poll() is not None:
        return
    try:
        if NT:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(grace)
    except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


class Earlier:
    """A ComfyUI this studio started in an earlier run (the window was closed without stopping it). Only its PID is known,
    so it is checked to still be a Python running main.py before it counts as ours."""

    def __init__(self, pid: int):
        self.pid = pid

    def poll(self):
        try:
            if NT:
                r = subprocess.run(["tasklist", "/FI", f"PID eq {self.pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                return None if '"python' in (r.stdout or "").lower() else 0
            if Path("/proc/self/cmdline").exists():
                return None if b"main.py" in Path(f"/proc/{self.pid}/cmdline").read_bytes() else 0
            os.kill(self.pid, 0)
            return None
        except (OSError, subprocess.TimeoutExpired):
            return 0

    def wait(self, timeout):
        end = time.time() + timeout
        while self.poll() is None:
            if time.time() > end:
                raise subprocess.TimeoutExpired("ComfyUI", timeout)
            time.sleep(0.3)

    def kill(self):
        os.kill(self.pid, signal.SIGTERM if NT else signal.SIGKILL)


def venv_python(d: Path) -> Path:
    return d / ("Scripts/python.exe" if NT else "bin/python")


def is_comfy(d: Path) -> bool:
    return (d / "main.py").is_file() and (d / "nodes.py").is_file() and (d / "comfy").is_dir()


def comfy_python(d: Path) -> Path | None:
    """The Python that belongs to a ComfyUI folder: ours, a venv, or the portable build's embedded one."""
    for p in (venv_python(d / ".venv"), venv_python(d / "venv"), d.parent / "python_embeded" / "python.exe"):
        if p.is_file():
            return p
    return None


def _version(d: Path) -> str | None:
    f = d / "comfyui_version.py"
    m = re.search(r'__version__\s*=\s*"([^"]+)"', f.read_text(encoding="utf-8", errors="replace")) if f.is_file() else None
    return m.group(1) if m else None


class EnvService:
    def __init__(self, studio):
        self.s = studio
        self.proc: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self._gpu: tuple[float, dict] | None = None
        try:
            old = read_json(self._pid_file())
            if old.get("url") == studio.cfg.comfyui.url:
                self.proc = Earlier(int(old["pid"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _pid_file(self) -> Path:
        return self.s.ws.root / "run" / "comfyui.json"

    # ---------------------------------------------------------------- places
    @property
    def c(self):
        return self.s.cfg.envs

    @property
    def root(self) -> Path:
        return Path(self.c.root).expanduser() if self.c.root else default_root()

    def log_file(self, name: str) -> Path:
        return self.s.ws.root / "logs" / f"{name}.log"

    def _remember(self, **kv) -> None:
        save_config_tree({f"envs.{k}": v for k, v in kv.items()}, self.s.config_path)
        for k, v in kv.items():
            setattr(self.c, k, v)

    # ---------------------------------------------------------------- status
    def gpu(self) -> dict:
        if self._gpu and time.time() - self._gpu[0] < 60:
            return self._gpu[1]
        out: dict = {"name": None, "vram_gb": None, "driver": None}
        exe = shutil.which("nvidia-smi")
        if exe:
            try:
                r = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=15,
                                   **({"creationflags": subprocess.CREATE_NO_WINDOW} if NT else {}))
                line = (r.stdout or "").strip().splitlines()
                if r.returncode == 0 and line:
                    n, mem, drv = [x.strip() for x in line[0].split(",")][:3]
                    out = {"name": n, "vram_gb": round(float(mem) / 1024, 1), "driver": drv}
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        self._gpu = (time.time(), out)
        return out

    def _disk(self) -> dict:
        p = self.root
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            u = shutil.disk_usage(p)
            return {"free_gb": round(u.free / 1e9, 1), "total_gb": round(u.total / 1e9, 1)}
        except OSError:
            return {"free_gb": None, "total_gb": None}

    def _job(self, component: str) -> dict | None:
        for j in self.s.jobs.list(200):
            if j["kind"] == "env_install" and j["params"].get("component") == component:
                return {k: j.get(k) for k in ("id", "status", "progress", "message", "error", "error_code", "finished_at")}
        return None

    def comfy_dir(self) -> Path | None:
        for d in (self.c.comfyui_dir, str(self.root / "ComfyUI")):
            if d and is_comfy(Path(d)):
                return Path(d)
        return None

    def comfy_state(self) -> dict:
        d = self.comfy_dir()
        prov = self.s.registry.get("comfyui")
        st = prov.status()
        mine = self.proc is not None and self.proc.poll() is None
        py = Path(self.c.comfyui_python) if self.c.comfyui_python else (comfy_python(d) if d else None)
        state = "running" if st.available else "starting" if mine else "stopped" if d and py and py.is_file() else "broken" if d else "missing"
        out = {"id": "comfyui", "state": state, "managed": mine, "dir": str(d) if d else None, "python": str(py) if py else None,
               "version": st.details.get("comfyui_version") or (_version(d) if d else None), "url": self.s.cfg.comfyui.url,
               "is_mock": bool(st.details.get("is_mock")), "need_gb": NEED_GB["comfyui"], "job": self._job("comfyui"), "models": None}
        if d:
            out["models"] = {f: self._files(d / "models" / f) for f in MODEL_FOLDERS if (d / "models" / f).is_dir()}
        out["local_url"] = urlparse(self.s.cfg.comfyui.url).hostname in ("127.0.0.1", "localhost", "::1")
        return out

    @staticmethod
    def _files(d: Path) -> list[dict]:
        out = []
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() in MODEL_EXT + PICKLE_EXT and p.is_file():
                out.append({"name": p.relative_to(d).as_posix(), "gb": round(p.stat().st_size / 1e9, 2)})
        return out[:300]

    def tripo_dir(self) -> Path | None:
        for d in (self.c.triposr_dir, str(self.root / "TripoSR")):
            if d and (Path(d) / "tsr" / "system.py").is_file():
                return Path(d)
        return None

    def tripo_state(self) -> dict:
        d = self.tripo_dir()
        py = Path(self.c.triposr_python) if self.c.triposr_python else (venv_python(d / ".venv") if d else None)
        w = d / "weights" if d else None
        parts = {"program": bool(d), "python": bool(py and py.is_file()), "model": bool(w and (w / "model.ckpt").is_file() and (w / "config.yaml").is_file())}
        info = {}
        if d and (d / "studio_install.json").is_file():
            try:
                info = read_json(d / "studio_install.json")
            except (OSError, ValueError):
                pass
        parts["check"] = bool(info.get("ok"))
        ready = all(parts.values())
        return {"id": "triposr", "state": "ready" if ready else "broken" if d else "missing", "parts": parts, "dir": str(d) if d else None,
                "python": str(py) if py else None, "need_gb": NEED_GB["triposr"], "job": self._job("triposr"),
                "torch": info.get("torch"), "cuda": info.get("cuda")}

    def found(self) -> list[dict]:
        """ComfyUI folders already on this computer (usual places only; no disk scan)."""
        home = Path.home()
        spots = [home / "ComfyUI", home / "Documents" / "ComfyUI", home / "Desktop" / "ComfyUI", home / "Downloads" / "ComfyUI"]
        spots += [home / x / "ComfyUI_windows_portable" / "ComfyUI" for x in ("", "Documents", "Desktop", "Downloads")]
        if NT:
            for drive in "CDEFG":
                r = Path(f"{drive}:/")
                spots += [r / "ComfyUI", r / "ComfyUI_windows_portable" / "ComfyUI", r / "AI" / "ComfyUI", r / "AI" / "ComfyUI_windows_portable" / "ComfyUI"]
        cur, out = self.comfy_dir(), []
        for p in dict.fromkeys(spots):
            try:
                if is_comfy(p) and p != cur:
                    out.append({"dir": str(p), "version": _version(p), "python": bool(comfy_python(p))})
            except OSError:
                continue
        return out

    def status(self) -> dict:
        comfy = self.comfy_state()
        have = {f["name"].split("/")[-1] for fs in (comfy["models"] or {}).values() for f in fs}
        jobs = [{k: j.get(k) for k in ("id", "status", "progress", "message", "label", "error")} for j in self.s.jobs.list(200)
                if j["kind"] == "env_model" and (j["status"] in ("queued", "running") or now() - (j.get("finished_at") or 0) < 3600)]
        return {"root": str(self.root), "root_default": not self.c.root, "disk": self._disk(), "gpu": self.gpu(),
                "platform": platform.system(), "components": [comfy, self.tripo_state()], "found": self.found() if comfy["state"] in ("missing", "broken") else [],
                "catalog": [{**{k: v for k, v in m.items() if k != "path"}, "installed": m["file"] in have, "source": self._hf(m["path"])} for m in CATALOG],
                "folders": list(MODEL_FOLDERS), "downloads": jobs}

    def _hf(self, path: str) -> str:
        return (self.c.hf_endpoint or "https://huggingface.co").rstrip("/") + "/" + path

    def log_tail(self, name: str, lines: int = 200) -> dict:
        if name not in ("comfyui", "install-comfyui", "install-triposr", "triposr"):
            raise StudioError("Unknown log", code="bad_request")
        f = self.log_file(name)
        if not f.is_file():
            return {"lines": []}
        with open(f, "rb") as h:
            h.seek(max(0, f.stat().st_size - 200_000))
            text = h.read().decode("utf-8", errors="replace")
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)     # colour codes
        return {"lines": [x.split("\r")[-1] for x in text.splitlines()][-lines:], "file": str(f)}

    # ---------------------------------------------------------------- install (job handlers)
    def install(self, component: str) -> dict:
        if component not in NEED_GB:
            raise StudioError(f"Unknown environment {component}", code="bad_request")
        j = self._job(component)
        if j and j["status"] in ("queued", "running"):
            raise StudioError("This install is already running", code="busy")
        name = {"comfyui": "ComfyUI", "triposr": "TripoSR"}[component]
        return self.s.jobs.submit("env_install", {"component": component}, label=f"install {name}")

    def job_install(self, p: dict, ctx: JobContext) -> dict:
        comp = p["component"]
        log = self.log_file(f"install-{comp}")
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "w", encoding="utf-8") as h:
            h.write(f"# {comp} install {time.strftime('%Y-%m-%d %H:%M:%S')} -> {self.root}\n")
        free = self._disk()["free_gb"]
        fresh = not (self.root / {"comfyui": "ComfyUI", "triposr": "TripoSR"}[comp]).exists()
        if fresh and free is not None and free < NEED_GB[comp]:
            raise GenerationError(f"Not enough disk space: about {NEED_GB[comp]} GB needed, {free} GB free. Choose another install folder in the settings.", "disk_full")
        self.root.mkdir(parents=True, exist_ok=True)
        return self._install_comfy(ctx, log) if comp == "comfyui" else self._install_tripo(ctx, log)

    def _run(self, argv: list, ctx: JobContext, log: Path, *, at: float, to: float, label: str, cwd: Path | None = None, env: dict | None = None,
             timeout: float = 7200) -> list[str]:
        """One install step: output to the log, last line as progress message, cancellable."""
        ctx.check_cancel()
        ctx.progress(at, label)
        tail: deque = deque(maxlen=400)
        e = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "UV_NO_PROGRESS": "1", "NO_COLOR": "1", "UV_PYTHON_INSTALL_DIR": str(self.root / "python"),
             "UV_CACHE_DIR": str(self.root / "cache"), "UV_HTTP_TIMEOUT": "120", **(env or {})}
        for k in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
            if k not in (env or {}):
                e.pop(k, None)
        with open(log, "a", encoding="utf-8") as h:
            h.write(f"\n## {label}\n$ {' '.join(map(str, argv))}\n")
            h.flush()
            try:
                proc = subprocess.Popen([str(a) for a in argv], cwd=str(cwd) if cwd else None, env=e, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", **_flags())
            except OSError as ex:
                raise GenerationError(f"{label}: could not start {Path(str(argv[0])).name}: {ex}", "install_failed") from None

            def pump():
                for line in proc.stdout:
                    h.write(line)
                    h.flush()
                    if line.strip():
                        tail.append(line.rstrip())
            th = threading.Thread(target=pump, daemon=True)
            th.start()
            t0 = time.time()
            try:
                while proc.poll() is None:
                    if ctx.cancel_event.wait(0.5):
                        raise Cancelled("Cancelled by user")
                    t = time.time() - t0
                    if t > timeout:
                        raise GenerationError(f"{label}: no end after {timeout / 60:.0f} minutes", "install_failed")
                    ctx.progress(at + (to - at) * (1 - 2 ** (-t / 120)), f"{label} · {t // 60:.0f}:{t % 60:02.0f}" + (f" · {tail[-1][:90]}" if tail else ""))
            finally:
                kill_tree(proc)
                th.join(5)
        if proc.returncode != 0:
            why = next((x for x in reversed(tail) if re.search(r"error|fail|refused|denied|not found|no space", x, re.I)), tail[-1] if tail else "")
            raise GenerationError(f"{label} failed: {why[:400]}", "install_failed", {"log": str(log), "tail": list(tail)[-15:]})
        return list(tail)

    def _uv(self, ctx: JobContext, log: Path) -> str:
        own = self.root / "tools" / "uv"
        exe = next((p for p in own.rglob("uv.exe" if NT else "uv") if p.is_file()), None) if own.is_dir() else None
        if exe:
            return str(exe)
        found = shutil.which("uv")
        if found:
            return found
        self._run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location", "--target", own,
                   *(["--index-url", self.c.pip_index] if self.c.pip_index else []), "uv"], ctx, log, at=0.01, to=0.03, label="Getting the installer (uv)")
        exe = next((p for p in own.rglob("uv.exe" if NT else "uv") if p.is_file()), None)
        if not exe:
            raise GenerationError("uv was installed but its program was not found", "install_failed")
        return str(exe)

    def _pip(self, uv: str, py: Path, *args, torch: bool = False) -> list:
        """uv pip install into one environment, with the mirror and the PyTorch build from the settings."""
        cmd = [uv, "pip", "install", "--python", py]
        if self.c.pip_index:
            cmd += ["--index-url", self.c.pip_index]
        if torch and self.c.torch_backend != "pypi":
            cmd += ["--torch-backend", self.c.torch_backend or "auto"]
        return [*cmd, *args]

    def _gh(self, url: str) -> str:
        return (self.c.github_proxy.rstrip("/") + "/" + url) if self.c.github_proxy else url

    def _latest_tag(self, repo: str) -> str | None:
        """Newest release tag, read from the redirect of /releases/latest (no API rate limit)."""
        try:
            with request.urlopen(request.Request(self._gh(f"https://github.com/{repo}/releases/latest"), headers={"User-Agent": "ai-game-art-studio"}),
                                 timeout=20) as r:
                m = re.search(r"/releases/tag/([^/?#]+)$", r.geturl())
                return unquote(m.group(1)) if m else None
        except (error.URLError, OSError, ValueError):
            return None

    def _source(self, repo: str, dst: Path, check, ctx: JobContext, *, ref: str | None, span) -> None:
        """Download + unpack a GitHub archive into dst (built in a side folder first, so dst is never half done)."""
        if check(dst):
            return
        if dst.exists() and any(dst.iterdir()):
            raise GenerationError(f"{dst} exists but is not a complete {repo.split('/')[-1]}; rename or remove that folder and try again", "install_failed")
        refp = f"refs/tags/{ref}" if ref else "refs/heads/" + ("master" if "Comfy" in repo else "main")
        z = self.root / "downloads" / f"{repo.split('/')[-1]}-{ref or 'head'}.zip"
        fetch(self._gh(f"https://codeload.github.com/{repo}/zip/{refp}"), z, ctx, label=f"{repo.split('/')[-1]} {ref or ''}".strip(), span=span)
        tmp = self.root / "downloads" / f"unpack-{os.getpid()}"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            with zipfile.ZipFile(z) as zf:
                for n in zf.namelist():
                    safe_join(tmp, *[x for x in n.split("/") if x]) if n.strip("/") else None
                zf.extractall(tmp)
        except zipfile.BadZipFile:
            z.unlink(missing_ok=True)
            raise GenerationError("The downloaded archive is damaged; try again", "download_failed") from None
        inner = next(d for d in tmp.iterdir() if d.is_dir())
        if dst.exists():
            dst.rmdir()
        shutil.move(str(inner), str(dst))
        shutil.rmtree(tmp, ignore_errors=True)
        z.unlink(missing_ok=True)
        if not check(dst):
            raise GenerationError("The downloaded archive does not look right", "install_failed")

    def _venv(self, uv: str, d: Path, want: str, ctx, log, at, to) -> Path:
        py = venv_python(d / ".venv")
        if not py.is_file():
            self._run([uv, "venv", "--python", want, d / ".venv"], ctx, log, at=at, to=to, label="Creating a private Python")
        return py

    def _install_comfy(self, ctx: JobContext, log: Path) -> dict:
        uv = self._uv(ctx, log)
        d = self.comfy_dir() or self.root / "ComfyUI"
        if not is_comfy(d):
            ctx.progress(0.03, "Looking up the newest ComfyUI release")
            self._source(COMFY_REPO, d, is_comfy, ctx, ref=self._latest_tag(COMFY_REPO), span=(0.03, 0.08))
        py = comfy_python(d) or self._venv(uv, d, COMFY_PY, ctx, log, 0.08, 0.12)
        self._run(self._pip(uv, py, "torch", "torchvision", "torchaudio", torch=True), ctx, log, at=0.12, to=0.65, label="Installing PyTorch (about 3 GB)")
        self._run(self._pip(uv, py, "-r", d / "requirements.txt", torch=True), ctx, log, at=0.65, to=0.85, label="Installing ComfyUI's packages")
        out = self._run([py, "-c", "import torch,json;c=torch.cuda.is_available();print('RESULT '+json.dumps({'torch':torch.__version__,'cuda':c}))"],
                        ctx, log, at=0.85, to=0.87, label="Checking PyTorch")
        info = json.loads(next((x for x in out if x.startswith("RESULT ")), "RESULT {}")[7:])
        cpu = not info.get("cuda") and platform.system() != "Darwin"
        if self.gpu()["name"] and not info.get("cuda"):
            raise GenerationError(f"PyTorch {info.get('torch')} cannot use the {self.gpu()['name']}. Update the graphics driver, or choose an older PyTorch build "
                                  "(for example cu126) in the settings and install again.", "no_cuda")
        self._run([py, "main.py", "--quick-test-for-ci", "--disable-auto-launch", *(["--cpu"] if cpu else [])], ctx, log, at=0.87, to=0.95,
                  label="Starting ComfyUI once as a test", cwd=d, timeout=900)
        write_json(d / "studio_install.json", {"ok": True, "at": now(), **info})
        self._remember(comfyui_dir=str(d), comfyui_python=str(py), **({"comfyui_vram": "cpu"} if cpu else {}))
        started = None
        if not self.s.registry.get("comfyui").status().available:
            ctx.progress(0.96, "Starting ComfyUI")
            started = self.start(wait=120, ctx=ctx)
        return {"component": "comfyui", "dir": str(d), **info, "started": started, "next": "download_model"}

    def _install_tripo(self, ctx: JobContext, log: Path) -> dict:
        uv = self._uv(ctx, log)
        d = self.tripo_dir() or self.root / "TripoSR"
        self._source(TRIPO_REPO, d, lambda p: (p / "tsr" / "system.py").is_file(), ctx, ref=None, span=(0.03, 0.06))
        py = self._venv(uv, d, TRIPO_PY, ctx, log, 0.06, 0.1)
        # numpy<2 is given with torch so that both are chosen together
        self._run(self._pip(uv, py, "torch", "numpy<2", torch=True), ctx, log, at=0.1, to=0.45, label="Installing PyTorch (about 3 GB)")
        self._run(self._pip(uv, py, *TRIPO_PKGS, torch=True), ctx, log, at=0.45, to=0.55, label="Installing TripoSR's packages")
        out = self._run([py, HERE / "triposr_run.py", "--repo", d, "--check"], ctx, log, at=0.55, to=0.58, label="Checking TripoSR")
        info = json.loads(next((x for x in out if x.startswith("RESULT ")), "RESULT {}")[7:])
        if not info.get("mesh_ok"):
            raise GenerationError("The mesh step of TripoSR does not work in this environment", "install_failed")
        w = d / "weights"
        fetch(self._hf("stabilityai/TripoSR/resolve/main/config.yaml"), w / "config.yaml", ctx, label="TripoSR settings", span=(0.58, 0.59))
        fetch(self._hf("stabilityai/TripoSR/resolve/main/model.ckpt"), w / "model.ckpt", ctx, label="TripoSR model (1.7 GB)", span=(0.59, 0.96))
        code = "from huggingface_hub import hf_hub_download as g; print(g('facebook/dino-vitb16', 'config.json'))"
        self._run([py, "-c", code], ctx, log, at=0.96, to=0.98, label="Image encoder settings", env=self._hf_env(d))
        self._remember(triposr_dir=str(d), triposr_python=str(py))
        write_json(d / "studio_install.json", {"ok": True, "at": now(), **info})
        return {"component": "triposr", "dir": str(d), **info}

    def _hf_env(self, d: Path) -> dict:
        return {"HF_HOME": str(d / "hf"), "HF_ENDPOINT": (self.c.hf_endpoint or "https://huggingface.co").rstrip("/"), "HF_HUB_DISABLE_TELEMETRY": "1"}

    # ---------------------------------------------------------------- use an existing folder
    def adopt(self, folder: str) -> dict:
        d = Path(str(folder).strip().strip('"')).expanduser()
        if not is_comfy(d) and is_comfy(d / "ComfyUI"):
            d = d / "ComfyUI"
        if not is_comfy(d):
            raise StudioError(f"This is not a ComfyUI folder (main.py, nodes.py and comfy/ expected): {d}", code="bad_setting")
        py = comfy_python(d)
        self._remember(comfyui_dir=str(d), comfyui_python=str(py) if py else "")
        return self.status()

    # ---------------------------------------------------------------- run ComfyUI
    def _args(self, d: Path) -> list[str]:
        u = urlparse(self.s.cfg.comfyui.url)
        if u.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise StudioError("The ComfyUI address points to another computer; set it to http://127.0.0.1:8188 to run it here", code="remote_comfy")
        args = ["--listen", "127.0.0.1", "--port", str(u.port or 8188), "--disable-auto-launch"]
        if "--preview-method" not in self.c.comfyui_args:
            args += ["--preview-method", "auto"]        # live pictures on the dashboard
        if self.c.comfyui_vram != "auto":
            args.append("--" + self.c.comfyui_vram)
        return args + shlex.split(self.c.comfyui_args, posix=not NT)

    def start(self, wait: float = 0, ctx: JobContext | None = None) -> dict:
        with self.lock:
            if self.s.registry.get("comfyui").status().available:
                return {"state": "running", "already": True}
            if self.proc is None or self.proc.poll() is not None:
                d = self.comfy_dir()
                py = Path(self.c.comfyui_python) if self.c.comfyui_python else (comfy_python(d) if d else None)
                if not d or not py or not py.is_file():
                    raise StudioError("ComfyUI is not installed here yet", code="comfy_missing")
                log = self.log_file("comfyui")
                log.parent.mkdir(parents=True, exist_ok=True)
                args = self._args(d)
                with open(log, "wb") as h:
                    self.proc = subprocess.Popen([str(py), "-s", "main.py", *args], cwd=str(d), stdin=subprocess.DEVNULL, stdout=h, stderr=subprocess.STDOUT,
                                                 env={**{k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV")},
                                                      "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}, **_flags())
                write_json(self._pid_file(), {"pid": self.proc.pid, "url": self.s.cfg.comfyui.url, "at": now()})
        end = time.time() + wait
        while time.time() < end:
            if ctx:
                ctx.check_cancel()
            if self.proc.poll() is not None:
                tail = self.log_tail("comfyui", 12)["lines"]
                raise StudioError("ComfyUI stopped right after the start: " + " | ".join(x for x in tail if x.strip())[-600:], code="comfy_crashed")
            if self.s.registry.get("comfyui").status().available:
                return {"state": "running"}
            time.sleep(1)
        return {"state": "starting"}

    def stop(self) -> dict:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                raise StudioError("The studio did not start this ComfyUI, so it does not stop it. Close its own window.", code="not_managed")
            kill_tree(self.proc)
            self.proc = None
            self._pid_file().unlink(missing_ok=True)
        return {"state": "stopped"}

    def shutdown(self) -> None:
        if self.proc is not None and self.c.comfyui_stop_on_exit:
            kill_tree(self.proc, 5)
            self._pid_file().unlink(missing_ok=True)

    # ---------------------------------------------------------------- models
    def models_dir(self) -> Path:
        d = self.comfy_dir()
        if not d:
            raise StudioError("Install ComfyUI or choose its folder first", code="comfy_missing")
        return d / "models"

    def download_model(self, *, catalog: str | None = None, url: str | None = None, folder: str | None = None, filename: str | None = None,
                       allow_pickle: bool = False) -> dict:
        root = self.models_dir()
        if catalog:
            m = next((x for x in CATALOG if x["id"] == catalog), None)
            if not m:
                raise StudioError("Unknown model", code="bad_request")
            url, folder, filename = self._hf(m["path"]), m["folder"], m["file"]
        from ..settings import check_url
        url = check_url(str(url or ""), "Link")
        if folder not in MODEL_FOLDERS:
            raise StudioError(f"Choose a model folder: {list(MODEL_FOLDERS)}", code="bad_request")
        # a Hugging Face page link is turned into its download link
        url = re.sub(r"(huggingface\.co/[^?]+)/blob/", r"\1/resolve/", url)
        name = (filename or unquote(urlparse(url).path).split("/")[-1]).strip()
        if not re.match(r"^[\w][\w .()+-]{0,150}$", name):
            raise StudioError("Enter a file name for the model", code="bad_setting")
        ext = Path(name).suffix.lower()
        if ext not in MODEL_EXT and not (ext in PICKLE_EXT and allow_pickle):
            raise StudioError("Only .safetensors, .sft and .gguf files are accepted" if ext not in PICKLE_EXT else
                              f"{ext} files can run code when they are loaded. Prefer .safetensors, or confirm that you trust the source.",
                              code="pickle_model" if ext in PICKLE_EXT else "bad_setting")
        dst = safe_join(root, folder, name)
        if dst.is_file():
            raise StudioError(f"{name} is already there", code="exists")
        return self.s.jobs.submit("env_model", {"url": url, "folder": folder, "file": name}, label=f"download {name}")

    def job_model(self, p: dict, ctx: JobContext) -> dict:
        from ..secrets import get_secret
        host = urlparse(p["url"]).netloc
        tok = get_secret("hf_token") if host == "huggingface.co" else ""      # never sent to a mirror
        dst = safe_join(self.models_dir(), p["folder"], p["file"])
        fetch(p["url"], dst, ctx, token=tok, label=p["file"])
        prov = self.s.registry.get("comfyui")
        prov._object_info_cache = None      # ComfyUI re-reads its folders on the next /object_info
        return {"file": str(dst), "folder": p["folder"]}

    # ---------------------------------------------------------------- run TripoSR
    def run_triposr(self, image: Path, out: Path, ctx: JobContext, resolution: int = 192) -> dict:
        st = self.tripo_state()
        if st["state"] != "ready":
            raise GenerationError("TripoSR is not installed yet (System & settings → Environments)", "triposr_missing")
        d = Path(st["dir"])
        log = self.log_file("triposr")
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(f"# TripoSR {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
        lines = self._run([st["python"], HERE / "triposr_run.py", "--repo", d, "--weights", d / "weights", "--image", image, "--out", out,
                           "--device", self.c.triposr_device, "--resolution", int(resolution)], ctx, log, at=0.05, to=0.85, label="TripoSR",
                          env={**self._hf_env(d), "HF_HUB_OFFLINE": "1"}, timeout=3600)
        if not Path(out).is_file():
            raise GenerationError("TripoSR finished without a mesh", "no_outputs")
        return json.loads(next((x for x in reversed(lines) if x.startswith("RESULT ")), "RESULT {}")[7:])
