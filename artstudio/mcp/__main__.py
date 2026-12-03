"""``python -m artstudio.mcp [serve|install|uninstall|status]``.

The MCP client may start us with any Python; if it lacks the studio's dependencies (Pillow), re-run with the
studio's own interpreter (<repo>/.venv) so the tool table can be loaded."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from . import ROOT
from .launch import studio_python


def _reexec_if_needed() -> None:
    if importlib.util.find_spec("PIL") is not None or os.environ.get("ARTSTUDIO_MCP_REEXEC") == "1":
        return
    py = studio_python()
    if Path(py).resolve() == Path(sys.executable).resolve():
        sys.stderr.write("artstudio.mcp: Pillow is missing; install requirements.txt (or run start.ps1 once)\n")
        return
    env = dict(os.environ, ARTSTUDIO_MCP_REEXEC="1", PYTHONUTF8="1",
               PYTHONPATH=os.pathsep.join(x for x in (str(ROOT), os.environ.get("PYTHONPATH", "")) if x))
    sys.exit(subprocess.call([py, "-X", "utf8", "-m", "artstudio.mcp", *sys.argv[1:]], env=env))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv and not argv[0].startswith("-") else "serve"
    rest = argv[1:] if argv and not argv[0].startswith("-") else argv
    if cmd == "serve":
        _reexec_if_needed()
        from .server import serve
        return serve(rest)
    from .install import main as install_main
    return install_main([cmd, *rest])


if __name__ == "__main__":
    sys.exit(main() or 0)
