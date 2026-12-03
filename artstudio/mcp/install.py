"""Register / unregister the studio's MCP server with agent clients (user level: visible from every folder).

Claude Code: ``claude mcp add-json --scope user`` when the ``claude`` CLI is on PATH, else ``~/.claude.json``
(mcpServers). Codex: a marked ``[mcp_servers.ai-game-art-studio]`` table in ``$CODEX_HOME/config.toml``
(default ``~/.codex``). Inside this repository Claude Code also finds ``.mcp.json`` by itself.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import ROOT, SERVER_NAME
from .launch import studio_python

BEGIN = f"# >>> {SERVER_NAME} (managed by `python -m artstudio mcp install`; remove with `mcp uninstall`)"
END = f"# <<< {SERVER_NAME}"
CLIENTS = ("claude", "codex")


def server_spec(config: str | None = None) -> dict:
    env = {"PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}
    for k in ("ARTSTUDIO_WORKSPACE", "ARTSTUDIO_ASSETS_LOCAL", "ARTSTUDIO_CONFIG"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    args = ["-X", "utf8", "-m", "artstudio.mcp", "serve"] + (["--config", str(Path(config).resolve())] if config else [])
    return {"command": studio_python(), "args": args, "env": env}


# ---------------------------------------------------------------- Claude Code
def claude_json() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json"


def _claude_cli() -> str | None:
    return shutil.which("claude") or shutil.which("claude.cmd")


def _run(cmd: list[str]) -> tuple[int, str]:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


def _write_json_atomic(path: Path, data: dict) -> None:
    if path.is_file():
        shutil.copyfile(path, path.with_name(path.name + ".artstudio-backup"))
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def claude_install(spec: dict, dry_run: bool = False, use_cli: bool = True) -> dict:
    cli = _claude_cli() if use_cli else None
    entry = {"type": "stdio", **spec}
    if dry_run:
        return {"client": "claude", "via": "claude CLI" if cli else str(claude_json()), "entry": entry, "dry_run": True}
    if cli:
        _run([cli, "mcp", "remove", "--scope", "user", SERVER_NAME])
        code, out = _run([cli, "mcp", "add-json", "--scope", "user", SERVER_NAME, json.dumps(entry)])
        if code == 0:
            return {"client": "claude", "via": "claude CLI", "installed": True, "output": out}
    f = claude_json()
    data = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    data.setdefault("mcpServers", {})[SERVER_NAME] = entry
    _write_json_atomic(f, data)
    return {"client": "claude", "via": str(f), "installed": True}


def claude_uninstall(dry_run: bool = False, use_cli: bool = True) -> dict:
    cli = _claude_cli() if use_cli else None
    if dry_run:
        return {"client": "claude", "dry_run": True}
    removed = False
    if cli:
        code, _ = _run([cli, "mcp", "remove", "--scope", "user", SERVER_NAME])
        removed = code == 0
    f = claude_json()
    if f.is_file():
        data = json.loads(f.read_text(encoding="utf-8"))
        if SERVER_NAME in (data.get("mcpServers") or {}):
            del data["mcpServers"][SERVER_NAME]
            _write_json_atomic(f, data)
            removed = True
    return {"client": "claude", "removed": removed}


def claude_status() -> dict:
    f = claude_json()
    try:
        entry = (json.loads(f.read_text(encoding="utf-8")).get("mcpServers") or {}).get(SERVER_NAME) if f.is_file() else None
    except ValueError:
        entry = None
    return {"client": "claude", "registered": bool(entry), "entry": entry, "file": str(f)}


# ---------------------------------------------------------------- Codex
def codex_toml() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)      # a JSON string is a valid TOML basic string


def codex_block(spec: dict) -> str:
    env = ", ".join(f"{k} = {_toml_str(v)}" for k, v in spec["env"].items())
    return "\n".join([BEGIN, f"[mcp_servers.{SERVER_NAME}]", f"command = {_toml_str(spec['command'])}",
                      "args = [" + ", ".join(_toml_str(a) for a in spec["args"]) + "]", f"env = {{ {env} }}",
                      "startup_timeout_sec = 60", "tool_timeout_sec = 3700", END, ""])


def _strip_codex(text: str) -> tuple[str, bool]:
    """Remove our marked block, and an unmarked [mcp_servers.<name>] table (+ its sub-tables) if one exists."""
    before = text
    text = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "", text, flags=re.S)
    lines, out, skip = text.splitlines(keepends=True), [], False
    head = re.compile(r"^\s*\[\s*mcp_servers\.(\"?)" + re.escape(SERVER_NAME) + r"\1\s*(\.|\])")
    for ln in lines:
        if ln.lstrip().startswith("["):
            skip = bool(head.match(ln))
        if not skip:
            out.append(ln)
    text = "".join(out)
    return text, text != before


def codex_install(spec: dict, dry_run: bool = False) -> dict:
    f = codex_toml()
    block = codex_block(spec)
    if dry_run:
        return {"client": "codex", "file": str(f), "block": block, "dry_run": True}
    text = f.read_text(encoding="utf-8") if f.is_file() else ""
    text, _ = _strip_codex(text)
    if text and not text.endswith("\n"):
        text += "\n"
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.is_file():
        shutil.copyfile(f, f.with_name(f.name + ".artstudio-backup"))
    f.write_text(text + ("\n" if text.strip() else "") + block, encoding="utf-8")
    return {"client": "codex", "file": str(f), "installed": True}


def codex_uninstall(dry_run: bool = False) -> dict:
    f = codex_toml()
    if not f.is_file():
        return {"client": "codex", "removed": False}
    text, changed = _strip_codex(f.read_text(encoding="utf-8"))
    if changed and not dry_run:
        shutil.copyfile(f, f.with_name(f.name + ".artstudio-backup"))
        f.write_text(text, encoding="utf-8")
    return {"client": "codex", "removed": changed, **({"dry_run": True} if dry_run else {})}


def codex_status() -> dict:
    f = codex_toml()
    text = f.read_text(encoding="utf-8") if f.is_file() else ""
    return {"client": "codex", "registered": f"[mcp_servers.{SERVER_NAME}]" in text, "file": str(f)}


# ---------------------------------------------------------------- entry
def _clients(v: str) -> list[str]:
    return list(CLIENTS) if v == "all" else [v]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m artstudio mcp", description="MCP server for agents")
    ap.add_argument("action", choices=["install", "uninstall", "status", "tools"])
    ap.add_argument("--client", choices=[*CLIENTS, "all"], default="all")
    ap.add_argument("--config", help="studio.config.json the server should use")
    ap.add_argument("--dry-run", action="store_true", help="show what would be written")
    ap.add_argument("--no-cli", action="store_true", help="edit ~/.claude.json directly instead of using the claude CLI")
    a = ap.parse_args(argv)
    out: dict = {"server": SERVER_NAME, "repo": str(ROOT), "time": time.time()}
    if a.action == "tools":
        from .server import tool_defs
        out["tools"] = [t["name"] for t in tool_defs()]
    elif a.action == "status":
        from .launch import StudioClient
        c = StudioClient(a.config)
        info = c.info()
        out.update(clients=[claude_status(), codex_status()],
                   studio={"running": c.alive(info), "url": (info or {}).get("url"), "workspace": str(c.ws)},
                   project_file=str(ROOT / ".mcp.json"), project_file_present=(ROOT / ".mcp.json").is_file())
    elif a.action == "install":
        spec = server_spec(a.config)
        out["spec"] = spec
        out["results"] = [claude_install(spec, a.dry_run, not a.no_cli) if c == "claude" else codex_install(spec, a.dry_run)
                          for c in _clients(a.client)]
        out["next"] = "Restart the agent (new session); tell it: 'AI Game Art Studio is available as an MCP tool'."
    else:
        out["results"] = [claude_uninstall(a.dry_run, not a.no_cli) if c == "claude" else codex_uninstall(a.dry_run)
                          for c in _clients(a.client)]
    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 0
