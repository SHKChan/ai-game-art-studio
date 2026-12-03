"""MCP server for agents (stdlib JSON-RPC over stdio; zero extra dependencies).

``python -m artstudio.mcp`` serves the studio's declarative ops (artstudio/ops.py, ``mcp=True``, never human-only) as MCP
tools. It proxies every call to the running web studio over ``/api/agent/ops`` (one process owns the workspace and the
job queue, and the person sees agent jobs live) and starts the studio in the background when it is not running.
``python -m artstudio mcp install`` registers the server with Claude Code / Codex for every folder.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]       # repository root (contains artstudio/)
SERVER_NAME = "ai-game-art-studio"
