"""Settings centre: every option of ``studio.config.json`` a person may change from the UI, with type, range and help.

``describe`` feeds the settings page; ``apply`` validates, saves the file and updates the running studio (providers are
rebuilt, so a new ComfyUI address or Blender path works at once). A value that comes from an environment variable is
shown as locked: the variable would win again at the next start.

Executable paths are accepted only for an existing file whose name matches the expected program.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import Config, save_config_tree
from .util import StudioError


@dataclass
class Setting:
    key: str
    type: str                       # str | int | float | bool | enum | url | dir | exe
    group: str
    label: tuple[str, str]          # (English, Chinese)
    help: tuple[str, str] = ("", "")
    choices: tuple = ()
    minimum: float | None = None
    maximum: float | None = None
    env: str = ""                   # environment variable that overrides it
    restart: bool = False
    exe: str = ""                   # regex on the file name for type exe


GROUPS = {
    "general": ("General", "通用"), "comfyui": ("ComfyUI", "ComfyUI"), "codex": ("Codex CLI", "Codex CLI"),
    "envs": ("Local AI environments", "本地 AI 环境"), "network": ("Downloads & mirrors", "下载与镜像"),
    "char3d": ("3D pipeline", "3D 流水线"),
}
VRAM = ("auto", "highvram", "normalvram", "lowvram", "novram", "cpu")

SPEC: list[Setting] = [
    Setting("workspace", "dir", "general", ("Workspace folder", "工作区文件夹"),
            ("Projects, assets and jobs live here. Empty = the workspace folder next to the studio.",
             "项目、素材和任务都存放在这里。留空 = 工作室目录下的 workspace。"), env="ARTSTUDIO_WORKSPACE", restart=True),
    Setting("port", "int", "general", ("Port", "端口"), minimum=1024, maximum=65535, env="ARTSTUDIO_PORT", restart=True),
    Setting("language", "enum", "general", ("CLI / API message language", "命令行与接口消息语言"), choices=("en", "zh-CN"), env="ARTSTUDIO_LANG"),
    Setting("prompt_language", "enum", "general", ("Default prompt language", "默认提示词语言"),
            ("English is followed more reliably by most image models.", "多数图像模型对英文提示词更稳定。"), choices=("en", "zh-CN")),
    Setting("ffmpeg_bin", "exe", "general", ("ffmpeg program", "ffmpeg 程序"),
            ("Only for importing videos. Empty = found on PATH.", "仅导入视频时需要。留空 = 从 PATH 查找。"), env="ARTSTUDIO_FFMPEG", exe=r"ffmpeg"),
    Setting("job_workers", "int", "general", ("Parallel jobs", "并行任务数"), minimum=1, maximum=8, restart=True),
    Setting("comfyui.url", "url", "comfyui", ("Server address", "服务地址"),
            ("Your ComfyUI, on this computer or another one on your network.", "你的 ComfyUI，本机或局域网内的另一台电脑均可。"), env="COMFYUI_URL"),
    Setting("comfyui.api_key_env", "str", "comfyui", ("Token variable name", "令牌的环境变量名"),
            ("Only behind an authenticating proxy: the NAME of the environment variable that holds the bearer token.",
             "仅在 ComfyUI 前面有鉴权代理时需要：存放令牌的环境变量的名称。")),
    Setting("comfyui.job_timeout_s", "int", "comfyui", ("Job timeout (s)", "单次任务超时（秒）"), minimum=10, maximum=86400, env="COMFYUI_TIMEOUT"),
    Setting("comfyui.connect_timeout_s", "int", "comfyui", ("Connect timeout (s)", "连接超时（秒）"), minimum=1, maximum=120),
    Setting("comfyui.use_websocket", "bool", "comfyui", ("Live progress (WebSocket)", "实时进度（WebSocket）")),
    Setting("codex_bin", "exe", "codex", ("Codex program", "Codex 程序"), ("Empty = found on PATH.", "留空 = 从 PATH 查找。"),
            env="ARTSTUDIO_CODEX", exe=r"codex"),
    Setting("codex_timeout", "int", "codex", ("Timeout per call (s)", "单次调用超时（秒）"), minimum=30, maximum=3600),
    Setting("envs.root", "dir", "envs", ("Install folder", "安装位置"),
            ("One-click installs go here (ComfyUI needs about 12 GB plus models). Choose a drive with space and a path without a sync folder.",
             "一键部署的环境装在这里（ComfyUI 约需 12 GB，另加模型）。请选择空间充足、不在网盘同步目录里的位置。")),
    Setting("envs.comfyui_dir", "dir", "envs", ("ComfyUI folder", "ComfyUI 文件夹"),
            ("Filled in by the installer, or point it at the ComfyUI you already have.", "安装后自动填写，也可以指向你已有的 ComfyUI。")),
    Setting("envs.comfyui_vram", "enum", "envs", ("ComfyUI memory mode", "ComfyUI 显存模式"),
            ("6 GB cards: lowvram if auto runs out of memory.", "6 GB 显卡：auto 爆显存时改用 lowvram。"), choices=VRAM),
    Setting("envs.comfyui_args", "str", "envs", ("Extra ComfyUI flags", "ComfyUI 额外启动参数")),
    Setting("envs.comfyui_autostart", "bool", "envs", ("Start ComfyUI with the studio", "随工作室一起启动 ComfyUI")),
    Setting("envs.comfyui_stop_on_exit", "bool", "envs", ("Stop it when the studio closes", "关闭工作室时一并停止")),
    Setting("envs.triposr_dir", "dir", "envs", ("TripoSR folder", "TripoSR 文件夹")),
    Setting("envs.triposr_device", "enum", "envs", ("TripoSR device", "TripoSR 运算设备"), choices=("auto", "cuda", "cpu")),
    Setting("envs.torch_backend", "enum", "network", ("PyTorch build", "PyTorch 版本"),
            ("auto detects the graphics driver. Pick an older cuXXX build for older cards.", "auto 会按显卡驱动自动选择；老显卡可改选较旧的 cuXXX。"),
            choices=("auto", "cpu", "cu118", "cu121", "cu124", "cu126", "cu128", "cu129", "cu130", "cu132", "pypi")),
    Setting("envs.pip_index", "url", "network", ("PyPI mirror", "PyPI 镜像"),
            ("Empty = pypi.org.", "留空 = pypi.org。国内可填清华等镜像的 simple 地址。")),
    Setting("envs.hf_endpoint", "url", "network", ("Hugging Face address", "Hugging Face 地址"),
            ("Model downloads use it; a mirror with the same paths works.", "模型从这里下载；可填路径规则相同的镜像站。")),
    Setting("envs.github_proxy", "url", "network", ("GitHub download prefix", "GitHub 下载前缀"),
            ("Put in front of GitHub addresses, only if GitHub is slow for you.", "会加在 GitHub 地址前面，仅在访问 GitHub 很慢时使用。")),
    Setting("blender_bin", "exe", "char3d", ("Blender program", "Blender 程序"),
            ("Blender 5.3 or newer. Empty = found automatically.", "需要 Blender 5.3 或更新版本。留空 = 自动查找。"), env="ARTSTUDIO_BLENDER", exe=r"blender"),
    Setting("char3d.python_bin", "exe", "char3d", ("Python with scipy", "带 scipy 的 Python"),
            ("Empty = the studio's own Python.", "留空 = 使用工作室自己的 Python。"), exe=r"python"),
    Setting("char3d.comfy_vram_mode", "enum", "char3d", ("Free GPU memory between 3D jobs", "3D 任务之间释放显存"), choices=("free_after", "keep")),
    Setting("char3d.hd_size", "int", "char3d", ("HD render size", "高清渲染尺寸"), minimum=64, maximum=1024),
    Setting("char3d.pixel_canvas", "int", "char3d", ("Pixel sprite size", "像素精灵尺寸"), minimum=16, maximum=256),
]
BY_KEY = {s.key: s for s in SPEC}


def _get(cfg: Config, key: str) -> Any:
    cur: Any = cfg
    for k in key.split("."):
        cur = getattr(cur, k)
    return cur


def _set(cfg: Config, key: str, value: Any) -> None:
    *parents, leaf = key.split(".")
    cur: Any = cfg
    for k in parents:
        cur = getattr(cur, k)
    setattr(cur, leaf, value)


def check_url(v: str, what: str = "Address") -> str:
    v = v.strip().rstrip("/")
    u = urlparse(v)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise StudioError(f"{what} must start with http:// or https://", code="bad_url")
    if u.username or u.password:
        raise StudioError(f"{what} must not contain a user name or password; use the key field", code="bad_url")
    return v


def validate(s: Setting, v: Any) -> Any:
    name = s.label[0]
    if s.type == "bool":
        if not isinstance(v, bool):
            raise StudioError(f"{name} must be on or off", code="bad_setting")
        return v
    if s.type in ("int", "float"):
        try:
            v = int(v) if s.type == "int" else float(v)
        except (TypeError, ValueError):
            raise StudioError(f"{name} must be a number", code="bad_setting") from None
        if (s.minimum is not None and v < s.minimum) or (s.maximum is not None and v > s.maximum):
            raise StudioError(f"{name} must be between {s.minimum:g} and {s.maximum:g}", code="bad_setting")
        return v
    v = str(v or "").strip()
    if len(v) > 1000 or any(c in v for c in "\x00\r\n"):
        raise StudioError(f"{name} is not valid", code="bad_setting")
    if s.type == "enum":
        if v not in s.choices:
            raise StudioError(f"{name} must be one of {list(s.choices)}", code="bad_setting")
        return v
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1].strip()         # "Copy as path" in Windows Explorer adds quotes
    if not v:
        return Config.__dataclass_fields__["envs"].default_factory().hf_endpoint if s.key == "envs.hf_endpoint" else ""
    if s.type == "url":
        return check_url(v, name)
    if s.type == "dir":
        p = Path(v).expanduser()
        if not p.is_absolute():
            raise StudioError(f"{name} must be a full path", code="bad_setting")
        if s.key in ("envs.comfyui_dir", "envs.triposr_dir") and not p.is_dir():
            raise StudioError(f"{name}: this folder does not exist: {p}", code="bad_setting")
        return str(p)
    if s.type == "exe":
        p = Path(v).expanduser()
        if not p.is_file():
            raise StudioError(f"{name}: file not found: {p}", code="bad_setting")
        if not re.search(s.exe, p.name, re.I):
            raise StudioError(f"{name}: {p.name} does not look like the right program", code="bad_setting")
        return str(p)
    return v


def describe(studio) -> dict:
    from .config import config_file_path
    d = Config()
    out = []
    for s in SPEC:
        env_on = bool(s.env and os.environ.get(s.env))
        out.append({"key": s.key, "type": s.type, "group": s.group, "label": s.label[0], "label_zh": s.label[1],
                    "help": s.help[0], "help_zh": s.help[1], "choices": list(s.choices), "min": s.minimum, "max": s.maximum,
                    "value": _get(studio.cfg, s.key), "default": _get(d, s.key), "locked_by": s.env if env_on else None,
                    "restart": s.restart})
    return {"groups": [{"id": k, "label": v[0], "label_zh": v[1]} for k, v in GROUPS.items()], "settings": out,
            "file": str(config_file_path(studio.config_path))}


def apply(studio, updates: dict) -> dict:
    if not isinstance(updates, dict) or not updates:
        raise StudioError("Nothing to change", code="bad_request")
    clean, restart = {}, []
    for k, v in updates.items():
        s = BY_KEY.get(k)
        if not s:
            raise StudioError(f"Unknown setting {k}", code="bad_request")
        if s.env and os.environ.get(s.env):
            raise StudioError(f"{s.label[0]} is set by the environment variable {s.env}; change it there", code="setting_locked")
        clean[k] = validate(s, v)
        if s.restart and clean[k] != _get(studio.cfg, k):
            restart.append(k)
    save_config_tree(clean, studio.config_path)
    for k, v in clean.items():
        if not BY_KEY[k].restart:       # a new workspace / port applies at the next start
            _set(studio.cfg, k, v)
    studio.reload_providers()
    return {"saved": sorted(clean), "restart_needed": restart, **describe(studio)}
