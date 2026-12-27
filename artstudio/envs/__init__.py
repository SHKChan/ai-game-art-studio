"""Local AI environments: find, install, start and stop ComfyUI and TripoSR from the studio.

What an install does (every step is skipped when it is already done, so an interrupted install continues):
  1. checks the disk and gets ``uv`` (a fast Python installer; a private copy under <root>/tools)
  2. downloads the program's source from GitHub (the release archive; no git needed)
  3. creates a private Python environment (uv fetches a fitting Python when there is none)
  4. installs PyTorch for this computer's graphics card, then the program's own requirements
  5. TripoSR: downloads its model
  6. starts it once as a test and connects the studio to it

Nothing is installed system-wide; removing <root>/<name> removes it. Installs are human-only: agents can read the
status but not start an install. Subprocesses use fixed argument lists.
"""
from __future__ import annotations

from .service import EnvService

__all__ = ["EnvService"]
