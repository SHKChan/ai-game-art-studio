"""Runtimes the 3D pipeline drives: Blender, the studio's Python (tools needing scipy) and ComfyUI.

* BlenderRunner — ``blender -b [file.blend] --factory-startup -P <artstudio/char3d/blender/script.py> -- <args>``
  with a fixed argument list (never ``shell=True``). Settings travel as script arguments or ``ART3D_*``
  environment variables, exactly as the owner's scripts expect. The log goes to ``<run>/<script>.log``;
  the studio checks the exit code and the expected output files (it does not parse the log).
* ToolRunner — ``<python> artstudio/char3d/tools/<script>.py <args>`` (prepare_multiview_inputs,
  postprocess_pixel_seq, verify_idle_walk_sync need numpy + Pillow + scipy: ``pip install -e .[3d]``).
* ComfyRunner — submits an API prompt (``comfy_prompts``), uploads inputs through ``/upload/image`` and downloads
  results through ``/view``; no ComfyUI install path is used, so ComfyUI may run on another machine.

GPU_LOCK serialises GPU work: on a 6 GB card ComfyUI and Blender rendering must not run at the same time.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib import parse

from ..config import Config
from ..providers.base import Cancelled, GenerationError, JobContext
from ..util import StudioError

log = logging.getLogger("artstudio.char3d")
GPU_LOCK = threading.Lock()
HERE = Path(__file__).resolve().parent
BLENDER_SCRIPTS = HERE / "blender"
TOOL_SCRIPTS = HERE / "tools"
_VERSION_RE = re.compile(r"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?")


class StepError(StudioError):
    """A pipeline step failed; ``code`` is stable (blender_missing, scipy_missing, unreachable, ...)."""


def _no_window() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}


def _command(raw: str) -> list[str] | None:
    """A path or a command line (tests use "python tests/fake_blender.py")."""
    parts = shlex.split(raw, posix=os.name != "nt") if (" " in raw and not Path(raw).exists()) else [raw]
    parts = [p.strip('"') for p in parts]
    exe = shutil.which(parts[0]) or (parts[0] if Path(parts[0]).exists() else None)
    return [exe, *parts[1:]] if exe else None


# ---------------------------------------------------------------- Blender
def resolve_blender(cfg: Config) -> list[str] | None:
    """config blender_bin > ARTSTUDIO_BLENDER > PATH > newest "Blender Foundation/Blender x.y" on Windows."""
    raw = (cfg.blender_bin or os.environ.get("ARTSTUDIO_BLENDER", "")).strip()
    if raw:
        return _command(raw)
    exe = shutil.which("blender")
    if exe:
        return [exe]
    if os.name == "nt":
        base = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        found = sorted(base.glob("Blender */blender.exe"), key=lambda p: _ver_tuple(p.parent.name))
        if found:
            return [str(found[-1])]
    return None


def _ver_tuple(text: str) -> tuple[int, int]:
    m = re.search(r"(\d+)\.(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def blender_version(cmd: list[str], timeout: float = 60) -> tuple[int, int, int] | None:
    try:
        r = subprocess.run([*cmd, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, **_no_window())
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = _VERSION_RE.search(r.stdout or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def blender_health(cfg: Config) -> dict:
    cmd = resolve_blender(cfg)
    need = _ver_tuple(cfg.char3d.min_blender)
    if not cmd:
        return {"ok": False, "code": "blender_missing", "required": cfg.char3d.min_blender,
                "fix": f"Install Blender {cfg.char3d.min_blender}+ and set blender_bin in studio.config.json "
                       r"(or ARTSTUDIO_BLENDER), e.g. D:\Blender 5.3\blender.exe"}
    ver = blender_version(cmd)
    if not ver:
        return {"ok": False, "code": "blender_unreadable", "command": cmd, "fix": "blender --version did not answer"}
    ok = ver[:2] >= need
    return {"ok": ok, "version": ".".join(map(str, ver)), "required": cfg.char3d.min_blender, "command": cmd,
            **({} if ok else {"code": "blender_too_old", "fix": f"Upgrade Blender to {cfg.char3d.min_blender}+"})}


def _watch(proc: subprocess.Popen, ctx: JobContext | None, timeout: float, what: str) -> None:
    t0 = time.time()
    while proc.poll() is None:
        if ctx and ctx.cancel_event.is_set():
            proc.kill()
            raise Cancelled("Cancelled by user")
        if time.time() - t0 > timeout:
            proc.kill()
            raise StepError(f"{what} timed out after {timeout:.0f}s", code="timeout")
        time.sleep(0.1)


def _tail(path: Path, n: int = 30) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except OSError:
        return []


def _run_logged(argv: list[str], run_dir: Path, log_name: str, env: dict | None, ctx, timeout: float, what: str,
                missing_code: str) -> float:
    run_dir.mkdir(parents=True, exist_ok=True)
    logf_path = run_dir / f"{log_name}.log"
    full_env = dict(os.environ)
    full_env.update({k: str(v) for k, v in (env or {}).items()})
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    t0 = time.time()
    with open(logf_path, "w", encoding="utf-8") as logf:
        try:
            proc = subprocess.Popen(argv, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    cwd=str(run_dir), env=full_env, **_no_window())
        except OSError as e:
            raise StepError(f"Could not start {what}: {e}", code=missing_code) from e
        _watch(proc, ctx, timeout, what)
    if proc.returncode != 0:
        raise StepError(f"{what} failed (exit {proc.returncode})", code="step_failed", log=logf_path.name,
                        log_tail=_tail(logf_path))
    return round(time.time() - t0, 2)


class BlenderRunner:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def run(self, script: str, args: list[str], run_dir: Path, ctx: JobContext | None = None, blend: Path | None = None,
            env: dict | None = None, log_name: str | None = None) -> float:
        cmd = resolve_blender(self.cfg)
        if not cmd:
            raise StepError("Blender is not installed or not configured (blender_bin)", code="blender_missing")
        script_path = BLENDER_SCRIPTS / f"{script}.py"
        if not script_path.is_file():
            raise StepError(f"Blender step script missing: {script_path.name}", code="script_missing")
        argv = [*cmd, "-b"]
        if blend:
            argv.append(str(blend))
        argv += ["--factory-startup", "-P", str(script_path), "--", *[str(a) for a in args]]
        log.info("blender script=%s run_dir=%s", script, run_dir)
        return _run_logged(argv, run_dir, log_name or script, env, ctx, self.cfg.char3d.blender_timeout_s,
                           f"Blender {script}", "blender_missing")


# ---------------------------------------------------------------- Python tools
def python_cmd(cfg: Config) -> list[str]:
    return _command(cfg.char3d.python_bin) if cfg.char3d.python_bin else [sys.executable]


def tools_health(cfg: Config) -> dict:
    cmd = python_cmd(cfg)
    if not cmd:
        return {"ok": False, "code": "python_missing", "fix": "char3d.python_bin does not exist"}
    try:
        r = subprocess.run([*cmd, "-c", "import numpy, PIL, scipy; print(scipy.__version__)"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60, **_no_window())
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "code": "python_missing", "fix": str(e)}
    if r.returncode != 0:
        return {"ok": False, "code": "scipy_missing", "python": cmd,
                "fix": "pip install -e .[3d]  (or: pip install scipy) for the studio's Python, or set char3d.python_bin"}
    return {"ok": True, "python": cmd, "scipy": r.stdout.strip()}


class ToolRunner:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def run(self, script: str, args: list[str], run_dir: Path, ctx: JobContext | None = None,
            log_name: str | None = None) -> float:
        cmd = python_cmd(self.cfg)
        if not cmd:
            raise StepError("char3d.python_bin does not exist", code="python_missing")
        argv = [*cmd, str(TOOL_SCRIPTS / f"{script}.py"), *[str(a) for a in args]]
        try:
            return _run_logged(argv, run_dir, log_name or script, None, ctx, self.cfg.char3d.tool_timeout_s,
                               f"{script}.py", "python_missing")
        except StepError as e:
            if any("No module named 'scipy'" in line for line in e.params.get("log_tail", [])):
                raise StepError("scipy is not installed for the studio's Python (pip install -e .[3d])",
                                code="scipy_missing") from None
            raise


# ---------------------------------------------------------------- ComfyUI
class ComfyRunner:
    """Runs one API prompt on the studio's ComfyUI server (HTTP + WebSocket progress + cancel)."""

    OUTPUT_KEYS = ("3d", "meshes", "files", "images", "gifs", "videos")

    def __init__(self, cfg: Config, provider):
        self.cfg = cfg
        self.provider = provider  # providers.comfyui.ComfyUIProvider

    def check(self) -> dict:
        st = self.provider.status()
        if not st.available:
            raise StepError(f"ComfyUI is not reachable: {st.reason}", code="unreachable")
        return st.details

    def run(self, prompt: dict, uploads: dict[str, Path], run_dir: Path, ctx: JobContext, want_ext: str = ".glb",
            label: str = "comfy") -> dict:
        details = self.check()
        http = self.provider.http
        prompt = json.loads(json.dumps(prompt))
        t0 = time.time()
        for node_id, src in uploads.items():
            r = http.upload_image(Path(src), subfolder="artstudio_char3d")
            prompt[str(node_id)]["inputs"]["image"] = (r.get("subfolder") + "/" if r.get("subfolder") else "") + r["name"]
        client_id = uuid.uuid4().hex
        resp = http.post("/prompt", {"prompt": prompt, "client_id": client_id}, timeout=30)
        if resp.get("node_errors"):
            raise StepError(f"ComfyUI rejected the {label} workflow", code="invalid_workflow", node_errors=resp["node_errors"])
        prompt_id = resp["prompt_id"]
        ctx.state.update(char3d_prompt_id=prompt_id)
        log.info("comfy %s submitted prompt_id=%s", label, prompt_id)
        old_timeout = self.provider.cfg.job_timeout_s
        self.provider.cfg.job_timeout_s = self.cfg.char3d.comfy_timeout_s
        try:
            history = self.provider._wait(prompt_id, client_id, ctx)
        finally:
            self.provider.cfg.job_timeout_s = old_timeout
        entry = history.get(prompt_id, {})
        if entry.get("status", {}).get("status_str") == "error":
            msgs = [m for m in entry["status"].get("messages", []) if m and m[0] == "execution_error"]
            raise StepError(f"ComfyUI {label} execution failed", code="execution_error", messages=msgs[:3])
        files = []
        for nid, out in entry.get("outputs", {}).items():
            for key in self.OUTPUT_KEYS:
                for item in out.get(key, []) or []:
                    if not isinstance(item, dict) or "filename" not in item:
                        continue
                    q = parse.urlencode({"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                                         "type": item.get("type", "output")})
                    data = http.get(f"/view?{q}", raw=True, timeout=300)
                    dst = run_dir / f"{label}_{nid}_{len(files):02d}{Path(item['filename']).suffix}"
                    dst.write_bytes(data)
                    files.append(dst)
        main = [f for f in files if f.suffix.lower() == want_ext]
        if not main:
            raise StepError(f"ComfyUI {label} finished but returned no {want_ext} file", code="no_outputs",
                            outputs=[f.name for f in files])
        return {"main": main[0], "files": files, "prompt_id": prompt_id, "seconds": round(time.time() - t0, 2),
                "is_test_fixture": bool(details.get("is_mock"))}

    def free(self) -> None:
        """Unload models between runs (the owner's 6 GB routine); servers without /free are tolerated."""
        if self.cfg.char3d.comfy_vram_mode != "free_after":
            return
        try:
            self.provider.http.post("/free", {"unload_models": True, "free_memory": True}, timeout=30)
        except GenerationError as e:
            log.warning("comfy /free failed: %s", e)

    def missing_models(self) -> list[str] | None:
        """Model files from comfy_prompts.REQUIRED_MODELS the server does not list (None if unknown)."""
        from .comfy_prompts import REQUIRED_MODELS
        try:
            info = self.provider.object_info(refresh=True)
        except GenerationError:
            return None
        listed = set()
        for node in info.values():
            for spec in (node.get("input", {}).get("required", {}) or {}).values():
                if isinstance(spec, list) and spec and isinstance(spec[0], list):
                    listed.update(str(x).replace("\\", "/").split("/")[-1] for x in spec[0])
        return [f"{folder}/{name}" for folder, name in REQUIRED_MODELS if name not in listed]
