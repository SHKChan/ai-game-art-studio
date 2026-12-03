"""Find / start the web studio for the MCP server (stdlib only)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import ROOT

START_TIMEOUT = 45.0


def studio_python() -> str:
    """The interpreter that has the studio's dependencies: <repo>/.venv if present, else this one."""
    for rel in ((".venv", "Scripts", "python.exe"), (".venv", "bin", "python")):
        p = ROOT.joinpath(*rel)
        if p.is_file() and (os.name == "nt") == (rel[1] == "Scripts"):
            return str(p)
    return sys.executable


def dotenv() -> dict:
    """KEY=VALUE lines of <repo>/.env (same rules as start.ps1), so a studio started by MCP sees the same settings."""
    out = {}
    f = ROOT / ".env"
    if not f.is_file():
        return out
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1].strip()
        if k.replace("_", "").isalnum():
            out[k] = v
    return out


def studio_env() -> dict:
    env = dict(os.environ)
    for k, v in dotenv().items():
        env.setdefault(k, v)            # the caller's own environment wins over .env
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", ARTSTUDIO_NO_UTF8_RELAUNCH="1",
               PYTHONPATH=os.pathsep.join(x for x in (str(ROOT), env.get("PYTHONPATH", "")) if x))
    return env


def workspace_root(config: str | None = None) -> Path:
    env = studio_env()
    saved = {k: os.environ.get(k) for k in env if k.startswith("ARTSTUDIO_")}
    try:
        os.environ.update({k: v for k, v in env.items() if k.startswith("ARTSTUDIO_")})
        from ..config import load_config
        return load_config(config).workspace_path
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class StudioUnavailable(RuntimeError):
    pass


class StudioCallError(RuntimeError):
    def __init__(self, msg: str, code: str = "error", status: int = 400):
        super().__init__(msg)
        self.code, self.status = code, status


class StudioClient:
    def __init__(self, config: str | None = None):
        self.config = config
        self.ws = workspace_root(config)
        self.info_file = self.ws / "run" / "studio.json"
        self.started_now = False

    # ---------- discovery
    def info(self) -> dict | None:
        try:
            return json.loads(self.info_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def alive(info: dict | None) -> bool:
        if not info or not info.get("url"):
            return False
        try:
            with urllib.request.urlopen(info["url"] + "health", timeout=2) as r:
                h = json.loads(r.read().decode("utf-8"))
            return h.get("ok") is True and h.get("pid", info.get("pid")) == info.get("pid")   # this workspace's studio
        except (OSError, ValueError, urllib.error.URLError):
            return False

    def ensure(self) -> dict:
        info = self.info()
        if self.alive(info):
            return info
        self._spawn()
        end = time.time() + START_TIMEOUT
        while time.time() < end:
            new = self.info()
            if new and new != info and self.alive(new):
                self.started_now = True
                return new
            if self._proc.poll() is not None:
                break
            time.sleep(0.3)
        log = self.ws / "run" / "studio.log"
        tail = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else ""
        raise StudioUnavailable(f"Could not start the studio (see {log}).\n{tail}")

    def _spawn(self) -> None:
        cmd = [studio_python(), "-X", "utf8", "-m", "artstudio", *(["--config", self.config] if self.config else []),
               "serve", "--auto-port"]
        (self.ws / "run").mkdir(parents=True, exist_ok=True)
        log = open(self.ws / "run" / "studio.log", "a", encoding="utf-8")     # noqa: SIM115 (child keeps it)
        kw: dict = {"cwd": str(ROOT), "env": studio_env(), "stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
        if os.name == "nt":   # outlive the agent session: own process group, no console window, out of its job
            flags = 0x00000200 | 0x08000000     # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            try:
                self._proc = subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kw)   # + CREATE_BREAKAWAY_FROM_JOB
                return
            except OSError:
                kw["creationflags"] = flags
        else:
            kw["start_new_session"] = True
        self._proc = subprocess.Popen(cmd, **kw)

    # ---------- calls
    def _request(self, info: dict, method: str, path: str, body: dict | None, timeout: float):
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else None
        req = urllib.request.Request(info["url"].rstrip("/") + path, data=data, method=method, headers={
            "Authorization": "Bearer " + info["agent_token"], "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode("utf-8"))
            except ValueError:
                err = {"error": str(e)}
            raise StudioCallError(err.get("error") or str(e), err.get("code") or "error", e.code) from None

    def call(self, name: str, args: dict, timeout: float = 600.0):
        info = self.ensure()
        try:
            return self._request(info, "POST", f"/api/agent/ops/{name}", args, timeout)
        except (urllib.error.URLError, ConnectionError) as e:
            if isinstance(e, urllib.error.URLError) and isinstance(getattr(e, "reason", None), TimeoutError):
                raise
            info = self.ensure()              # the studio went away (closed by the person): start it again once
            return self._request(info, "POST", f"/api/agent/ops/{name}", args, timeout)
