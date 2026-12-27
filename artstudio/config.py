"""Configuration: JSON file + ARTSTUDIO_* environment variables. No secrets are stored here."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("artstudio")
_ACTIVE_CFG: ContextVar[Config | None] = ContextVar("artstudio_active_cfg", default=None)
_WRITABLE_KEYS = frozenset({"assets_local"})


def default_workspace() -> Path:
    # Generated assets live outside the application source tree by default.
    return APP_ROOT / "workspace"


def default_assets_local() -> Path:
    return APP_ROOT / "assets_local"


def clean_dir_path(raw: str | os.PathLike) -> Path:
    """Normalise a user/env directory string without Path.resolve() (safe for virtual/cloud drives)."""
    s = str(raw).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    return Path(os.path.abspath(os.path.expanduser(s)))


def config_file_path(path: str | os.PathLike | None = None) -> Path:
    if path:
        return Path(path)
    env_cfg = os.environ.get("ARTSTUDIO_CONFIG", "").strip()
    if env_cfg:
        return Path(env_cfg)
    return APP_ROOT / "studio.config.json"


@dataclass
class ComfyConfig:
    url: str = "http://127.0.0.1:8188"
    connect_timeout_s: float = 5.0
    job_timeout_s: float = 600.0
    poll_interval_s: float = 1.0
    use_websocket: bool = True
    api_key_env: str = ""  # optional name of an env var holding a bearer token (never stored in config)


@dataclass
class Char3DConfig:
    """3D character pipeline (Blender + ComfyUI Pixal3D). See docs/char3d-pipeline.md."""
    min_blender: str = "5.3"
    python_bin: str = ""            # Python for tools needing scipy (default: the studio's own interpreter)
    comfy_vram_mode: str = "free_after"  # free_after: POST /free between 3D jobs (6 GB cards) | keep
    hd_size: int = 256              # export_sprite_sequence --hd-size
    pixel_canvas: int = 64          # --pixel-size (golden tier 64 px, ~58 px tall, engine scale 2)
    blender_timeout_s: int = 3600
    tool_timeout_s: int = 1800
    comfy_timeout_s: int = 3600


@dataclass
class EnvsConfig:
    """Local AI environments the studio can install and run (artstudio.envs). See docs/workbench.md."""
    root: str = ""                  # where one-click installs go (default: %LOCALAPPDATA% / ~/.local/share)
    comfyui_dir: str = ""           # ComfyUI folder (installed here or adopted)
    comfyui_python: str = ""        # its Python (default: found next to it)
    comfyui_vram: str = "auto"      # auto | highvram | normalvram | lowvram | novram | cpu
    comfyui_args: str = ""          # extra command-line flags for main.py
    comfyui_autostart: bool = False # start the managed ComfyUI together with the studio
    comfyui_stop_on_exit: bool = True
    triposr_dir: str = ""
    triposr_python: str = ""
    triposr_device: str = "auto"    # auto | cuda | cpu
    torch_backend: str = "auto"     # uv --torch-backend: auto detects the GPU driver; cpu, cu126, cu130 ...
    pip_index: str = ""             # PyPI mirror
    hf_endpoint: str = "https://huggingface.co"
    github_proxy: str = ""          # prefix for GitHub downloads where GitHub is slow


@dataclass
class Config:
    workspace: str = ""
    assets_local: str = ""
    host: str = "127.0.0.1"
    port: int = 8870
    ffmpeg_bin: str = ""
    comfyui: ComfyConfig = field(default_factory=ComfyConfig)
    # Default max paid/remote generation calls per unattended batch; batch jobs must set their own.
    default_generation_budget: int = 0
    log_level: str = "INFO"
    language: str = "en"            # en | zh-CN — CLI/API message language (UI chooses its own)
    prompt_language: str = "en"     # en | zh-CN — default generation prompt language
    codex_bin: str = ""             # path to the codex CLI (default: found on PATH, incl. codex.cmd on Windows)
    codex_timeout: int = 300        # seconds per Codex call (prompt writing / image generation)
    blender_bin: str = ""           # Blender 5.3+ executable (3D pipeline); default: PATH / Program Files
    char3d: Char3DConfig = field(default_factory=Char3DConfig)
    envs: EnvsConfig = field(default_factory=EnvsConfig)
    connections: list = field(default_factory=list)   # custom API / local endpoints (artstudio.connections)
    job_workers: int = 2            # parallel local jobs (restart needed)

    @property
    def workspace_path(self) -> Path:
        return Path(self.workspace).expanduser().resolve() if self.workspace else default_workspace()

    @property
    def assets_local_path(self) -> Path:
        return clean_dir_path(self.assets_local) if self.assets_local.strip() else default_assets_local()

    @property
    def packs_path(self) -> Path:
        env = os.environ.get("ARTSTUDIO_PACKS_DIR", "").strip()
        return clean_dir_path(env) if env else self.assets_local_path / "packs"

    @property
    def charkit_path(self) -> Path:
        env = os.environ.get("ARTSTUDIO_CHARKIT_DIR", "").strip()
        return clean_dir_path(env) if env else self.assets_local_path / "craftpix-base"

    def to_dict(self) -> dict:
        return asdict(self)


def _merge(cfg: Config, data: dict) -> None:
    for k, v in data.items():
        if k in ("comfyui", "char3d", "envs") and isinstance(v, dict):
            sub = getattr(cfg, k)
            for ck, cv in v.items():
                if hasattr(sub, ck):
                    setattr(sub, ck, cv)
        elif hasattr(cfg, k):
            setattr(cfg, k, v)


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg = Config()
    candidates = [Path(path)] if path else [Path(os.environ.get("ARTSTUDIO_CONFIG", "")), APP_ROOT / "studio.config.json"]
    for c in candidates:
        if c and str(c) not in ("", ".") and c.is_file():
            _merge(cfg, json.loads(c.read_text(encoding="utf-8")))
            break
    env = os.environ
    if env.get("ARTSTUDIO_WORKSPACE"):
        cfg.workspace = env["ARTSTUDIO_WORKSPACE"]
    if env.get("ARTSTUDIO_ASSETS_LOCAL"):
        cfg.assets_local = env["ARTSTUDIO_ASSETS_LOCAL"]
    if env.get("ARTSTUDIO_HOST"):
        cfg.host = env["ARTSTUDIO_HOST"]
    if env.get("ARTSTUDIO_PORT"):
        cfg.port = int(env["ARTSTUDIO_PORT"])
    if env.get("ARTSTUDIO_FFMPEG"):
        cfg.ffmpeg_bin = env["ARTSTUDIO_FFMPEG"]
    if env.get("ARTSTUDIO_CODEX"):
        cfg.codex_bin = env["ARTSTUDIO_CODEX"]
    if env.get("ARTSTUDIO_BLENDER"):
        cfg.blender_bin = env["ARTSTUDIO_BLENDER"]
    if env.get("ARTSTUDIO_LANG"):
        cfg.language = env["ARTSTUDIO_LANG"]
    if env.get("COMFYUI_URL"):
        cfg.comfyui.url = env["COMFYUI_URL"]
    if env.get("COMFYUI_TIMEOUT"):
        cfg.comfyui.job_timeout_s = float(env["COMFYUI_TIMEOUT"])
    return cfg


@contextmanager
def using_config(cfg: Config | None):
    """Bind a Config to the current context so helper modules (e.g. charkit) resolve paths from it."""
    token = _ACTIVE_CFG.set(cfg)
    try:
        yield
    finally:
        _ACTIVE_CFG.reset(token)


def _read_config_assets_local() -> str:
    p = config_file_path()
    if not p.is_file():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict):
        val = data.get("assets_local")
        if isinstance(val, str):
            return val.strip()
    return ""


def assets_local_dir(cfg: Config | None = None) -> Path:
    """Resolve the active assets_local directory (cfg > ARTSTUDIO_ASSETS_LOCAL > config file > default)."""
    active = cfg if cfg is not None else _ACTIVE_CFG.get()
    if active is not None and active.assets_local.strip():
        return active.assets_local_path
    env = os.environ.get("ARTSTUDIO_ASSETS_LOCAL", "").strip()
    if env:
        return clean_dir_path(env)
    if active is None:
        from_file = _read_config_assets_local()
        if from_file:
            return clean_dir_path(from_file)
    return default_assets_local()


def save_config_fields(updates: dict, path: str | os.PathLike | None = None) -> Path:
    """Update allowed keys in studio.config.json atomically and return the target path."""
    from .util import StudioError, write_json
    p = config_file_path(path)
    data = {}
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise StudioError("Config file must be a JSON object", code="bad_request")
    for k, v in updates.items():
        if k in _WRITABLE_KEYS:
            data[k] = v
    write_json(p, data)
    return p


def save_config_tree(updates: dict, path: str | os.PathLike | None = None) -> Path:
    """Write dotted keys ("comfyui.url": ...) into studio.config.json, keeping everything else. Callers validate
    the keys first (artstudio.settings / artstudio.connections)."""
    from .util import StudioError, write_json
    p = config_file_path(path)
    data = {}
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            raise StudioError(f"{p.name} is not valid JSON ({e}); fix or remove it first", code="bad_config") from None
        if not isinstance(data, dict):
            raise StudioError("Config file must be a JSON object", code="bad_request")
    for dotted, v in updates.items():
        cur = data
        *parents, leaf = dotted.split(".")
        for k in parents:
            if not isinstance(cur.get(k), dict):
                cur[k] = {}
            cur = cur[k]
        cur[leaf] = v
    write_json(p, data)
    return p


_TK_PICK_SCRIPT = (
    "import sys, tkinter as tk, tkinter.filedialog as fd; "
    "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
    "p = fd.askdirectory(initialdir=sys.argv[1] or None, title=sys.argv[2], mustexist=True) or ''; "
    "r.destroy(); sys.stdout.buffer.write(p.encode('utf-8'))"
)


def pick_directory(initial: str = "", title: str = "Select local assets folder") -> str | None:
    """Open the native OS folder picker in a helper process and return the chosen path or None if cancelled."""
    from .util import StudioError
    init_dir = ""
    if initial and isinstance(initial, str) and not any(ch in initial for ch in ("\x00", "\r", "\n")):
        cand = clean_dir_path(initial)
        if cand.is_dir():
            init_dir = str(cand)
        elif cand.parent.is_dir():
            init_dir = str(cand.parent)
    kw = {"capture_output": True, "timeout": 300}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        res = subprocess.run([sys.executable, "-c", _TK_PICK_SCRIPT, init_dir, title], **kw)
    except subprocess.TimeoutExpired:
        return None
    except OSError as e:
        raise StudioError(
            "System folder picker is unavailable on this machine; paste the folder path instead.",
            code="folder_picker_unavailable",
        ) from e
    if res.returncode != 0:
        raise StudioError(
            "System folder picker is unavailable on this machine; paste the folder path instead.",
            code="folder_picker_unavailable",
        )
    chosen = res.stdout.decode("utf-8", "replace").strip()
    return os.path.normpath(chosen) if chosen else None


def find_ffmpeg(cfg: Config) -> str | None:
    if cfg.ffmpeg_bin and Path(cfg.ffmpeg_bin).is_file():
        return cfg.ffmpeg_bin
    return shutil.which("ffmpeg")


def setup_logging(level: str = "INFO") -> None:
    """Structured (key=value) logging to stderr."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s level=%(levelname)s logger=%(name)s msg=%(message)s",
        stream=sys.stderr,
    )
