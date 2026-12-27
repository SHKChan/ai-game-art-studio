"""Test double for custom connections: an OpenAI-style image + chat API, a Stable Diffusion WebUI API, Gemini and a free-form
endpoint in one server. It returns the uploaded reference (hue-shifted) or a plain test square. TEST FIXTURE, never art.

    python tests/fake_ai_server.py [port]        # key: test-key-123
"""
import base64
import io
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw

KEY = "test-key-123"


def b64(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return base64.b64encode(b.getvalue()).decode()


def square():
    im = Image.new("RGB", (256, 256), (0, 200, 80))
    ImageDraw.Draw(im).rectangle((70, 60, 180, 220), fill=(220, 60, 40))
    return im


def shifted(raw):
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    bg = im.getpixel((1, 1))
    r, g, b = im.split()
    out = Image.merge("RGB", (b, r, g))
    mask = Image.eval(Image.merge("RGB", [Image.eval(c, lambda v, k=k: 255 if abs(v - k) > 12 else 0) for c, k in zip((r, g, b), bg)]).convert("L"), lambda v: 255 if v else 0)
    return Image.composite(out, im, mask)


class H(BaseHTTPRequestHandler):
    log = []            # (path, headers, body) of every request, for assertions
    fail = None         # e.g. 429 → every generation answers with that status
    polls = {}

    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        return KEY in (self.headers.get("Authorization", "") + self.headers.get("x-goog-api-key", "") + self.headers.get("X-Key", ""))

    def do_GET(self):
        H.log.append((self.path, dict(self.headers), None))
        if self.path.startswith(("/v1/", "/gem/")) and not self.authed():
            return self.send({"error": {"message": "bad key"}}, 401)
        if self.path == "/v1/models":
            return self.send({"data": [{"id": "pix-1"}, {"id": "writer-1"}]})
        if self.path.startswith("/gem/models"):
            return self.send({"models": [{"name": "models/gem-img"}]})
        if self.path == "/sdapi/v1/options":
            return self.send({"sd_model_checkpoint": "toon.safetensors"})
        if self.path == "/sdapi/v1/sd-models":
            return self.send([{"title": "toon.safetensors [abc]"}])
        m = re.match(r"/job/(\w+)", self.path)
        if m:
            H.polls[m[1]] = H.polls.get(m[1], 0) + 1
            return self.send({"status": "running"} if H.polls[m[1]] < 2 else {"status": "Succeeded", "out": {"images": [{"url": f"http://{self.headers['Host']}/img.png"}]}})
        if self.path == "/img.png":
            return self.send(base64.b64decode(b64(square())), ctype="image/png")
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        H.log.append((self.path, dict(self.headers), raw))
        if H.fail and "models" not in self.path:
            return self.send({"error": {"message": "slow down"}}, H.fail)
        if self.path.startswith(("/v1/", "/gem/")) and not self.authed():
            return self.send({"error": {"message": "bad key"}}, 401)
        if self.path == "/v1/images/generations":
            return self.send({"data": [{"b64_json": b64(square())}], "usage": {"total_tokens": 7}})
        if self.path == "/v1/images/edits":
            i = raw.index(b"\x89PNG")
            return self.send({"data": [{"b64_json": b64(shifted(raw[i:]))}]})
        if self.path == "/v1/chat/completions":
            text = json.dumps(json.loads(raw)["messages"], ensure_ascii=False)
            acts = re.findall(r"id=(\w+); name=[^;]*; frames=(\d+)", text)
            ans = {"identity": "FAKE-WRITER identity", "actions": [{"id": a, "poses": [f"pose {k + 1}" for k in range(int(n))], "prompt": f"FAKE-WRITER prompt {a}"} for a, n in acts]}
            return self.send({"choices": [{"message": {"content": "```json\n" + json.dumps(ans) + "\n```"}}]})
        body = json.loads(raw or b"{}")
        if self.path.startswith("/gem/models/"):
            pic = next((p["inlineData"]["data"] for p in body["contents"][0]["parts"] if "inlineData" in p), None)
            return self.send({"candidates": [{"content": {"parts": [{"text": "here"}, {"inlineData": {"mimeType": "image/png", "data": b64(shifted(base64.b64decode(pic)) if pic else square())}}]}}]})
        if self.path == "/sdapi/v1/txt2img":
            return self.send({"images": [b64(square())]})
        if self.path == "/sdapi/v1/img2img":
            return self.send({"images": [b64(shifted(base64.b64decode(body["init_images"][0])))]})
        if self.path == "/free":
            return self.send({"result": {"picture": b64(shifted(base64.b64decode(body["pic"])) if body.get("pic") else square())}, "echo": body})
        if self.path == "/queued":
            return self.send({"task": {"id": "t1"}})
        self.send({"ok": True})


def serve(port=0):
    H.log, H.fail, H.polls = [], None, {}
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


if __name__ == "__main__":
    s, u = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 9000)
    print(u, flush=True)
    threading.Event().wait()
