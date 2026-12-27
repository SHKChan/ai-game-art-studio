"""Providers for custom connections (artstudio.connections): OpenAI-compatible images, Gemini images, Stable Diffusion
WebUI, a free-form HTTP endpoint and extra ComfyUI servers, plus the OpenAI-compatible prompt writer.

Only urllib is used. Requests run in a helper thread so a job can be cancelled while a server is thinking; the key is
sent only to the connection's own host (dropped on a redirect to another host).
"""
from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import random
import socket
import threading
import time
import uuid
from pathlib import Path
from urllib import error, request
from urllib.parse import quote, urlparse

from PIL import Image

from .base import Cancelled, GenerationError, GenerationRequest, GenerationResult, JobContext, Provider, ProviderStatus

log = logging.getLogger("artstudio.connections")
MAX_ANSWER = 128 * 1024 * 1024


class _Redirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlparse(newurl).netloc != urlparse(req.full_url).netloc:
            for h in list(new.headers):
                if h.lower() not in ("accept", "user-agent"):
                    new.remove_header(h)
        return new


_OPENER = request.build_opener(_Redirect)


def _http(method: str, url: str, *, body: bytes | None = None, headers: dict | None = None, timeout: float = 60) -> tuple[bytes, str]:
    req = request.Request(url, data=body, method=method, headers={"User-Agent": "ai-game-art-studio", **(headers or {})})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            data = r.read(MAX_ANSWER + 1)
            if len(data) > MAX_ANSWER:
                raise GenerationError("The answer is too large", "bad_response")
            return data, r.headers.get("Content-Type", "")
    except error.HTTPError as e:
        text = e.read(4000).decode("utf-8", errors="replace")
        try:
            d = json.loads(text)
            m = d.get("error", d) if isinstance(d, dict) else d
            text = str(m.get("message") or m.get("detail") or m) if isinstance(m, dict) else str(m)
        except ValueError:
            pass
        code = {401: "auth_failed", 403: "auth_failed", 404: "not_found", 429: "rate_limited"}.get(e.code, "http_error")
        raise GenerationError(f"HTTP {e.code} from {urlparse(url).netloc}: {text[:500]}", code, {"status": e.code},
                              retryable=e.code in (429, 500, 502, 503, 504)) from None
    except (error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        why = getattr(e, "reason", e)
        slow = isinstance(why, (socket.timeout, TimeoutError))
        raise GenerationError(f"No answer from {urlparse(url).netloc} within {timeout:g} s" if slow else
                              f"Cannot reach {urlparse(url).netloc}: {why}", "timeout" if slow else "unreachable", retryable=True) from None


def _json(method, url, payload=None, *, headers=None, timeout=60) -> dict:
    h = {"Accept": "application/json", **(headers or {})}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    data, _ = _http(method, url, body=body, headers=h, timeout=timeout)
    try:
        return json.loads(data)
    except ValueError:
        raise GenerationError(f"{urlparse(url).netloc} did not answer with JSON (is the address right?)", "bad_response") from None


def cancellable(fn, ctx: JobContext, message: str, expect_s: float = 40, on_cancel=None):
    """Run a blocking call in a thread; keep the progress moving and stop waiting when the job is cancelled."""
    box: dict = {}

    def run():
        try:
            box["ok"] = fn()
        except BaseException as e:  # noqa: BLE001 - handed to the caller below
            box["err"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    t0 = time.time()
    while th.is_alive():
        th.join(0.25)
        if ctx.cancel_event.is_set():
            if on_cancel:
                on_cancel()
            raise Cancelled("Cancelled by user")
        t = time.time() - t0
        ctx.progress(0.1 + 0.8 * (1 - 2 ** (-t / expect_s)), f"{message} · {t:.0f} s")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def _image_bytes(value, timeout: float = 120) -> bytes:
    """base64 / data URL / http(s) link → image bytes."""
    if not isinstance(value, str) or not value:
        raise GenerationError("The answer has no image at the configured place", "bad_response")
    if value.startswith(("http://", "https://")):
        return _http("GET", value, timeout=timeout)[0]      # result links are fetched without the key
    try:
        return base64.b64decode(value.split(",", 1)[1] if value.startswith("data:") else value)
    except (binascii.Error, ValueError, IndexError):
        raise GenerationError("The image in the answer is neither base64 nor a link", "bad_response") from None


def _save(raw: bytes, out_dir: Path, i: int = 0) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            p = out_dir / f"image_{i:02d}.png"
            im.convert("RGBA").save(p)
            return p
    except (OSError, Image.DecompressionBombError) as e:
        raise GenerationError(f"The answer is not a readable image: {e}", "bad_response") from None


def _png(path: Path) -> bytes:
    b = io.BytesIO()
    with Image.open(path) as im:
        im.convert("RGBA").save(b, "PNG")
    return b.getvalue()


def _full_prompt(req: GenerationRequest) -> str:
    """For services without a negative prompt field."""
    return req.prompt + (f"\nAvoid: {req.negative_prompt}" if req.negative_prompt else "")


def dig(data, path: str):
    cur = data
    for part in [p for p in str(path).split(".") if p]:
        if isinstance(cur, list):
            cur = cur[int(part)] if part.lstrip("-").isdigit() and -len(cur) <= int(part) < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def fill(template, values: dict):
    """Replace {{name}} in every string of a JSON template. A string that IS one placeholder keeps the value's type."""
    if isinstance(template, dict):
        return {k: fill(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, values) for v in template]
    if isinstance(template, str):
        for k, v in values.items():
            if template.strip() == "{{" + k + "}}":
                return v
        for k, v in values.items():
            template = template.replace("{{" + k + "}}", "" if v is None else str(v))
    return template


class ConnectionProvider(Provider):
    """Base for custom image connections."""
    kind = "image_generation"
    counts_toward_budget = True
    grid_reference = False      # True: img2img needs an init image with the sheet's grid (Stable Diffusion family)

    def __init__(self, conn: dict, key: str):
        self.conn, self.key = conn, key
        self.id, self.name, self.o = conn["id"], conn["name"], conn["options"]
        self.base = conn["base_url"]
        self.timeout = conn["timeout_s"]
        self._st: tuple[float, ProviderStatus] | None = None

    def auth(self) -> dict:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def takes_image(self) -> bool:
        return True

    def capabilities(self) -> dict:
        return {"kinds": ["sheet", "pose_keyframe", "master_candidate", "remix"], "reference_images": self.takes_image(),
                "custom": True, "type": self.conn["type"], "model": self.conn["model"]}

    def status(self) -> ProviderStatus:
        from ..connections import TYPES
        d = {"url": self.base, "model": self.conn["model"] or None}
        if TYPES[self.conn["type"]]["key"] == "required" and not self.key:
            return ProviderStatus(False, "No API key yet — add it in System & settings → Connections", d)
        if self.conn["key_env"] and not self.key:
            return ProviderStatus(False, f"The environment variable {self.conn['key_env']} is empty", d)
        return self._reach(d)

    def _reach(self, d: dict) -> ProviderStatus:
        """Cloud services are not called just to show a status; the first generation or 'Test' tells."""
        return ProviderStatus(True, "", {**d, "verified": False})

    def need_image(self, req: GenerationRequest) -> Path | None:
        ref = Path(req.reference_images[0]) if req.reference_images else None
        if ref and not self.takes_image():
            raise GenerationError(f"{self.name} cannot use a reference image, so it cannot keep this character or edit this "
                                  "picture. Choose another generator for this step.", "no_reference_support")
        return ref

    def result(self, raws: list[bytes], req: GenerationRequest, extra: dict | None = None) -> GenerationResult:
        imgs = [_save(r, Path(req.out_dir), i) for i, r in enumerate(raws)]
        if not imgs:
            raise GenerationError("The service returned no image", "no_outputs")
        return GenerationResult(imgs, {"provider": self.id, "connection": self.name, "type": self.conn["type"],
                                       "server": urlparse(self.base).netloc, "model": self.conn["model"], **(extra or {})})


class OpenAIImageProvider(ConnectionProvider):
    def takes_image(self) -> bool:
        return bool(self.o.get("edits"))

    def generate(self, req, ctx):
        ref = self.need_image(req)
        fields = {"model": self.conn["model"], "prompt": _full_prompt(req), "n": 1,
                  "size": str(req.params.get("size") or self.o.get("size") or "1024x1024"), **(self.o.get("extra") or {})}

        def call():
            if ref is None:
                return _json("POST", self.base + "/images/generations", fields, headers=self.auth(), timeout=self.timeout)
            b = "----artstudio" + uuid.uuid4().hex
            parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v if isinstance(v, str) else json.dumps(v)}\r\n'.encode("utf-8")
                     for k, v in fields.items()]
            for p in req.reference_images[:4]:
                name = "image" if len(req.reference_images) == 1 else "image[]"
                parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="reference.png"\r\nContent-Type: image/png\r\n\r\n'.encode()
                             + _png(Path(p)) + b"\r\n")
            data, _ = _http("POST", self.base + "/images/edits", body=b"".join(parts) + f"--{b}--\r\n".encode(),
                            headers={**self.auth(), "Content-Type": f"multipart/form-data; boundary={b}"}, timeout=self.timeout)
            return json.loads(data)
        res = cancellable(call, ctx, self.name)
        items = res.get("data") if isinstance(res, dict) else None
        if not isinstance(items, list):
            raise GenerationError("The service returned no image list ('data')", "bad_response")
        raws = [_image_bytes(x.get("b64_json") or x.get("url")) for x in items if isinstance(x, dict)]
        return self.result(raws, req, {"usage": res.get("usage")})


class GeminiImageProvider(ConnectionProvider):
    def auth(self):
        return {"x-goog-api-key": self.key} if self.key else {}

    def generate(self, req, ctx):
        self.need_image(req)
        parts = [{"text": _full_prompt(req)}] + [{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(_png(Path(p))).decode()}}
                                                for p in req.reference_images[:6]]
        body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
                **(self.o.get("extra") or {})}
        url = f"{self.base}/models/{quote(self.conn['model'], safe='')}:generateContent"
        res = cancellable(lambda: _json("POST", url, body, headers=self.auth(), timeout=self.timeout), ctx, self.name)
        raws, texts = [], []
        for c in res.get("candidates") or []:
            for p in (c.get("content") or {}).get("parts") or []:
                d = p.get("inlineData") or p.get("inline_data")
                if d and d.get("data"):
                    raws.append(base64.b64decode(d["data"]))
                elif p.get("text"):
                    texts.append(p["text"])
        if not raws:
            why = " ".join(texts)[:400] or str((res.get("promptFeedback") or {}).get("blockReason") or
                                              next((c.get("finishReason") for c in res.get("candidates") or []), "no reason given"))
            raise GenerationError(f"The model returned no image: {why}", "no_outputs")
        return self.result(raws, req, {"usage": res.get("usageMetadata")})


class A1111Provider(ConnectionProvider):
    grid_reference = True

    def _reach(self, d):
        if self._st and time.time() - self._st[0] < 12:
            return self._st[1]
        try:
            opt = _json("GET", self.base + "/sdapi/v1/options", timeout=4)
            st = ProviderStatus(True, "", {**d, "model": self.conn["model"] or opt.get("sd_model_checkpoint"), "verified": True})
        except GenerationError as e:
            st = ProviderStatus(False, f"{e} (start the WebUI with --api)", d)
        self._st = (time.time(), st)
        return st

    def generate(self, req, ctx):
        o, p = self.o, req.params
        ref = self.need_image(req)
        body = {"prompt": req.prompt, "negative_prompt": req.negative_prompt, "steps": int(p.get("steps") or o["steps"]),
                "cfg_scale": float(p.get("cfg") or o["cfg_scale"]), "seed": int(req.seed if req.seed is not None else p.get("seed", -1)),
                "width": int(p.get("width") or o["width"]), "height": int(p.get("height") or o["height"]), "batch_size": 1}
        if p.get("sampler_name") or o.get("sampler_name"):
            body["sampler_name"] = p.get("sampler_name") or o["sampler_name"]
        model = p.get("checkpoint") or self.conn["model"]
        if model:
            body["override_settings"] = {"sd_model_checkpoint": model}
        path = "/sdapi/v1/txt2img"
        if ref:
            with Image.open(ref) as im:
                body["width"], body["height"] = (max(64, round(v / 8) * 8) for v in im.size)
            body.update(init_images=[base64.b64encode(_png(ref)).decode()], denoising_strength=float(p.get("denoise") or o["denoise"]))
            path = "/sdapi/v1/img2img"
        body.update(o.get("extra") or {})

        def stop():
            try:
                _http("POST", self.base + "/sdapi/v1/interrupt", body=b"{}", headers={"Content-Type": "application/json"}, timeout=5)
            except GenerationError:
                pass
        res = cancellable(lambda: _json("POST", self.base + path, body, timeout=self.timeout), ctx, self.name, on_cancel=stop)
        return self.result([_image_bytes(x) for x in (res.get("images") or [])[:1]], req,
                           {"params": {k: v for k, v in body.items() if k not in ("init_images", "prompt", "negative_prompt")}})


class HttpJsonProvider(ConnectionProvider):
    def auth(self):
        return {self.o.get("auth_header") or "Authorization": f"{self.o.get('auth_prefix') or ''}{self.key}"} if self.key else {}

    def takes_image(self):
        return bool(self.o.get("takes_image"))

    def generate(self, req, ctx):
        o, p = self.o, req.params
        ref = self.need_image(req)
        b64 = base64.b64encode(_png(ref)).decode() if ref else None
        seed = req.seed if req.seed is not None else p.get("seed")
        vals = {"prompt": req.prompt, "negative": req.negative_prompt, "seed": int(seed) if seed not in (None, -1) else random.randint(0, 2**31),
                "width": int(p.get("width") or o["width"]), "height": int(p.get("height") or o["height"]), "model": self.conn["model"],
                "strength": float(p.get("denoise") or 0.6), "image": b64, "image_url": f"data:image/png;base64,{b64}" if b64 else None}
        payload = json.dumps(fill(o["body"], vals), ensure_ascii=False).encode("utf-8")
        head = {**self.auth(), "Content-Type": "application/json"}
        data, ctype = cancellable(lambda: _http("POST", self.base, body=payload, headers=head, timeout=self.timeout), ctx, self.name)
        if ctype.startswith("image/") or not o["image_path"]:
            return self.result([data], req)
        try:
            res = json.loads(data)
        except ValueError:
            raise GenerationError("The endpoint did not answer with JSON or an image", "bad_response") from None
        if o.get("poll_url"):
            res = self._poll(res, ctx)
        v = dig(res, o["image_path"])
        return self.result([_image_bytes(x) for x in (v if isinstance(v, list) else [v])], req)

    def _poll(self, res, ctx):
        o = self.o
        jid = dig(res, o["id_path"])
        if jid is None:
            raise GenerationError(f"No job id at '{o['id_path']}' in the answer", "bad_response")
        url = o["poll_url"].replace("{{id}}", quote(str(jid), safe=""))
        same = urlparse(url).netloc == urlparse(self.base).netloc
        done, bad = ({x.strip().lower() for x in o[k].split(",")} for k in ("done", "failed"))
        end = time.time() + self.timeout
        while time.time() < end:
            ctx.check_cancel()
            r = _json("GET", url, headers=self.auth() if same else {}, timeout=30)
            st = str(dig(r, o["status_path"])).lower()
            if st in done:
                return r
            if st in bad:
                raise GenerationError(f"The service reports: {st}", "execution_error")
            ctx.progress(0.5, f"{self.name}: {st}")
            time.sleep(2)
        raise GenerationError(f"Timed out after {self.timeout} s", "timeout", retryable=True)


def comfy_provider(conn: dict, key: str, base_cfg, library):
    """An extra ComfyUI server: the normal provider with its own address."""
    from dataclasses import replace

    from .comfyui import ComfyUIProvider
    p = ComfyUIProvider(replace(base_cfg, url=conn["base_url"], api_key_env="", job_timeout_s=conn["timeout_s"]), library)
    p.id, p.name = conn["id"], conn["name"]
    p.http.headers = {"Authorization": f"Bearer {key}"} if key else {}
    return p


IMAGE_CLASSES = {"openai_image": OpenAIImageProvider, "gemini_image": GeminiImageProvider, "a1111": A1111Provider, "http_json": HttpJsonProvider}


def build(conn: dict, key: str, base_cfg, library) -> Provider | None:
    if conn["type"] == "comfyui":
        return comfy_provider(conn, key, base_cfg, library)
    cls = IMAGE_CLASSES.get(conn["type"])
    return cls(conn, key) if cls else None


# ---------------------------------------------------------------- text (prompt writer)
def chat_text(conn: dict, key: str, prompt: str, images: list[Path] | None = None) -> str:
    content: list | str = prompt
    if images and conn["options"].get("vision"):
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(_png(Path(p))).decode()}} for p in images]
    body = {"model": conn["model"], "messages": [{"role": "user", "content": content}],
            "temperature": conn["options"].get("temperature", 0.4), **(conn["options"].get("extra") or {})}
    r = _json("POST", conn["base_url"] + "/chat/completions", body, headers={"Authorization": f"Bearer {key}"} if key else {},
              timeout=conn["timeout_s"])
    t = dig(r, "choices.0.message.content")
    if isinstance(t, list):
        t = "".join(x.get("text", "") for x in t if isinstance(x, dict))
    if not isinstance(t, str) or not t.strip():
        raise GenerationError("The model returned no text", "bad_response")
    return t


# ---------------------------------------------------------------- "Test" button
def probe(conn: dict, key: str) -> dict:
    """Reach the server without generating anything. Returns {"ok", "message", "models": [...]}."""
    t, base = conn["type"], conn["base_url"]
    bearer = {"Authorization": f"Bearer {key}"} if key else {}
    t0 = time.time()
    models: list[str] = []
    note = ""
    try:
        if t in ("openai_image", "openai_chat"):
            r = _json("GET", base + "/models", headers=bearer, timeout=15)
            models = sorted(str(m.get("id")) for m in r.get("data") or [] if isinstance(m, dict))
        elif t == "gemini_image":
            r = _json("GET", base + "/models?pageSize=200", headers={"x-goog-api-key": key} if key else {}, timeout=15)
            models = sorted(str(m.get("name", "")).split("/")[-1] for m in r.get("models") or [])
        elif t == "a1111":
            models = [str(m.get("title") or m.get("model_name")) for m in _json("GET", base + "/sdapi/v1/sd-models", timeout=15)]
        elif t == "comfyui":
            r = _json("GET", base + "/system_stats", headers=bearer, timeout=15)
            note = f"ComfyUI {(r.get('system') or {}).get('comfyui_version') or ''}".strip()
        else:
            u = urlparse(base)
            with socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=8):
                note = "The server answers. The request itself is only tested by a real generation."
    except (GenerationError, OSError) as e:
        code = getattr(e, "code", "unreachable") or "unreachable"
        if code == "not_found" and t in ("openai_image", "openai_chat"):
            return {"ok": True, "models": [], "ms": int((time.time() - t0) * 1000), "code": "no_model_list",
                    "message": "The server answers but has no model list; check the model name yourself."}
        return {"ok": False, "models": [], "code": code, "message": str(e), "ms": int((time.time() - t0) * 1000)}
    out = {"ok": True, "models": models[:500], "ms": int((time.time() - t0) * 1000), "message": note}
    if conn["model"] and models and not any(conn["model"] in (m, m.split(" [")[0]) for m in models):
        out.update(code="model_unlisted", message=f"Connected, but the server does not list '{conn['model']}'.")
    return out
