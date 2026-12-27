"""Resumable downloads for installers and models: ``<name>.part`` + HTTP Range, progress, cancel, optional SHA-256."""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from urllib import error, request
from urllib.parse import urlparse

from ..providers.base import GenerationError, JobContext

CHUNK = 1 << 20


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return ""


class _NoAuthRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlparse(newurl).netloc != urlparse(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


_OPENER = request.build_opener(_NoAuthRedirect)


def fetch(url: str, dst: Path, ctx: JobContext, *, token: str = "", sha256: str | None = None, label: str = "",
          span: tuple[float, float] = (0.0, 1.0), attempts: int = 5) -> Path:
    """Download url to dst. Interrupted downloads continue where they stopped, also after a restart."""
    dst = Path(dst)
    if dst.is_file():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    label = label or dst.name
    lo, hi = span
    err: Exception | None = None
    for n in range(attempts):
        ctx.check_cancel()
        have = part.stat().st_size if part.is_file() else 0
        h = {"User-Agent": "ai-game-art-studio", "Accept-Encoding": "identity"}
        if have:
            h["Range"] = f"bytes={have}-"
        if token:
            h["Authorization"] = f"Bearer {token}"
        try:
            with _OPENER.open(request.Request(url, headers=h), timeout=60) as r:
                if "text/html" in (r.headers.get("Content-Type") or "") and not dst.suffix.lower() in (".html", ".htm"):
                    raise GenerationError(f"{urlparse(url).netloc} sent a web page instead of the file (wrong link, or a sign-in is "
                                          "needed)", "download_failed")
                resumed = r.status == 206
                if have and not resumed:
                    have = 0
                size = int(r.headers.get("Content-Length") or 0)
                total = have + size if size else 0
                free = shutil.disk_usage(dst.parent).free
                if size and free < size + 500_000_000:
                    raise GenerationError(f"Not enough disk space: {human(size)} needed, {human(free)} free on {dst.anchor or dst.parent}",
                                          "disk_full")
                t0, got = time.time(), 0
                with open(part, "ab" if resumed else "wb") as f:
                    while True:
                        ctx.check_cancel()
                        b = r.read(CHUNK)
                        if not b:
                            break
                        f.write(b)
                        got += len(b)
                        speed = got / max(0.1, time.time() - t0)
                        msg = f"{label}: {human(have + got)}" + (f" / {human(total)}" if total else "") + f" · {human(speed)}/s"
                        ctx.progress(lo + (hi - lo) * ((have + got) / total if total else 0.5), msg)
                if total and have + got < total:
                    raise ConnectionError("connection closed early")
            break
        except error.HTTPError as e:
            if e.code == 416 and have:          # the part file is already complete, or stale
                part.unlink(missing_ok=True)
                err = e
                continue
            if e.code in (401, 403, 404, 410):
                why = {401: "a sign-in or token is needed", 403: "access is refused", 404: "the file is not there", 410: "the file is gone"}[e.code]
                raise GenerationError(f"{urlparse(url).netloc}: {why} (HTTP {e.code})", "download_failed") from None
            err = e
        except (error.URLError, ConnectionError, TimeoutError, OSError) as e:
            if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
                raise GenerationError("The disk is full", "disk_full") from None
            err = e
        ctx.progress(lo, f"{label}: connection lost, trying again ({n + 1}/{attempts})")
        for _ in range(int(4 * min(8, 2 ** n))):
            ctx.check_cancel()
            time.sleep(0.25)
    else:
        raise GenerationError(f"Download failed: {getattr(err, 'reason', err)} ({urlparse(url).netloc})", "download_failed", retryable=True)
    if sha256:
        ctx.progress(hi, f"{label}: checking")
        d = hashlib.sha256()
        with open(part, "rb") as f:
            for b in iter(lambda: f.read(CHUNK), b""):
                d.update(b)
        if d.hexdigest().lower() != sha256.lower():
            part.unlink(missing_ok=True)
            raise GenerationError(f"{label}: the checksum does not match; the file was discarded", "download_failed")
    os.replace(part, dst)
    return dst
