"""Remix: make new assets out of existing ones with a chain of small, repeatable steps.

A chain is a list ``[{"op": "adjust", "hue": 40}, {"op": "outline", "width": 1}, ...]`` applied to a Clip (frames +
durations + pivot). Everything here is deterministic and offline; the AI redraw (``ai_redraw``) is a separate first step
done by ``artstudio.remix_service``. The chain is stored with the result, so it can be reopened, changed and applied to
other assets. ``OPS`` describes each step's parameters once; the UI, the CLI and MCP build their forms from it.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from PIL import Image

from .util import StudioError

MAX_FRAMES, MAX_SIDE, MAX_STEPS = 128, 2048, 24
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass
class Clip:
    frames: list            # HxWx4 uint8 arrays, all the same size
    durations: list
    pivot: tuple
    loop: bool = True
    pixel: bool = True
    notes: list = field(default_factory=list)

    @property
    def size(self):
        h, w = self.frames[0].shape[:2]
        return w, h

    def map(self, fn) -> "Clip":
        self.frames = [fn(f) for f in self.frames]
        return self


def from_images(frames, durations, pivot, loop=True, pixel=True) -> Clip:
    return Clip([np.asarray(f.convert("RGBA")).copy() for f in frames], [int(d) for d in durations], tuple(pivot), loop, pixel)


def to_images(c: Clip) -> list[Image.Image]:
    return [Image.fromarray(f, "RGBA") for f in c.frames]


# ---------------------------------------------------------------- helpers
def rgb(hexcol: str) -> np.ndarray:
    return np.array([int(hexcol[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)


def _on(a):
    return a[..., 3] > 0


def _put_rgb(a, new):
    out = a.copy()
    m = _on(a)
    out[..., :3][m] = np.clip(np.rint(new[m]), 0, 255).astype(np.uint8)
    return out


def _hls(c):
    c = c / 255.0
    mx, mn = c.max(-1), c.min(-1)
    lig, d = (mx + mn) / 2, mx - mn
    s = np.where(d == 0, 0, d / np.maximum(1e-6, 1 - np.abs(2 * lig - 1)))
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    dd = np.where(d == 0, 1, d)
    h = np.where(mx == r, ((g - b) / dd) % 6, np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4)) / 6
    return np.where(d == 0, 0, h), lig, np.clip(s, 0, 1)


def _from_hls(h, lig, s):
    c = (1 - np.abs(2 * lig - 1)) * s
    h6 = (h % 1.0) * 6
    x = c * (1 - np.abs(h6 % 2 - 1))
    z = np.zeros_like(c)
    i = np.floor(h6).astype(int) % 6
    ch = [np.choose(i, v) for v in ([c, x, z, z, x, c], [x, c, c, x, z, z], [z, z, x, c, c, x])]
    return (np.stack(ch, -1) + (lig - c / 2)[..., None]) * 255


def _lum(a):
    return (a[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32))


def _shift(a, dx, dy):
    out = np.zeros_like(a)
    h, w = a.shape[:2]
    if abs(dx) >= w or abs(dy) >= h:
        return out
    out[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] = a[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)]
    return out


def _dilate(m, n, diag=False):
    for _ in range(int(n)):
        g = m.copy()
        g[1:] |= m[:-1]; g[:-1] |= m[1:]; g[:, 1:] |= m[:, :-1]; g[:, :-1] |= m[:, 1:]
        if diag:
            g[1:, 1:] |= m[:-1, :-1]; g[:-1, :-1] |= m[1:, 1:]; g[1:, :-1] |= m[:-1, 1:]; g[:-1, 1:] |= m[1:, :-1]
        m = g
    return m


def _bbox(frames, floor=0):
    m = np.zeros(frames[0].shape[:2], bool)
    for f in frames:
        m |= f[..., 3] > floor
    ys, xs = np.nonzero(m)
    return None if not len(xs) else (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)


def pad(c: Clip, left=0, top=0, right=0, bottom=0) -> Clip:
    """Grow (or with negative values crop) the canvas; the pivot moves along."""
    w, h = c.size
    nw, nh = w + left + right, h + top + bottom
    if nw < 1 or nh < 1:
        raise StudioError("Nothing is left of the canvas", code="bad_remix")
    if max(nw, nh) > MAX_SIDE:
        raise StudioError(f"The result would be {nw}×{nh}; the limit is {MAX_SIDE} px", code="bad_remix")

    def f(a):
        out = np.zeros((nh, nw, 4), np.uint8)
        x0, y0 = max(0, -left), max(0, -top)
        x1, y1 = min(w, nw - left), min(h, nh - top)
        if x1 > x0 and y1 > y0:
            out[y0 + top:y1 + top, x0 + left:x1 + left] = a[y0:y1, x0:x1]
        return out
    c.map(f)
    c.pivot = (min(nw - 1, max(0, c.pivot[0] + left)), min(nh - 1, max(0, c.pivot[1] + top)))
    return c


def _room(c: Clip, need: int) -> Clip:
    """Make sure `need` free pixels surround the art (outline, glow), instead of cutting the effect off."""
    b = _bbox(c.frames)
    if not b:
        return c
    w, h = c.size
    return pad(c, max(0, need - b[0]), max(0, need - b[1]), max(0, need - (w - b[2])), max(0, need - (h - b[3])))


def _over(dst, src, blend="normal", opacity=1.0):
    """Composite src over dst (same size)."""
    sa = src[..., 3:4].astype(np.float32) / 255 * opacity
    da = dst[..., 3:4].astype(np.float32) / 255
    s, d = src[..., :3].astype(np.float32), dst[..., :3].astype(np.float32)
    mix = {"add": np.minimum(255, s + d), "screen": 255 - (255 - s) * (255 - d) / 255, "multiply": s * d / 255}.get(blend, s)
    if blend != "normal":           # blend only where there is something below, plain colour elsewhere
        s = mix * da + s * (1 - da)
    oa = sa + da * (1 - sa)
    col = np.where(oa > 0, (s * sa + d * da * (1 - sa)) / np.maximum(oa, 1e-6), 0)
    return np.concatenate([np.rint(col), np.rint(oa * 255)], -1).clip(0, 255).astype(np.uint8)


def _nn(a, w, h):
    return np.asarray(Image.fromarray(a, "RGBA").resize((max(1, w), max(1, h)), Image.NEAREST))


def _smooth(a, w, h):
    im = Image.fromarray(a, "RGBA").convert("RGBa").resize((max(1, w), max(1, h)), Image.LANCZOS)
    return np.asarray(im.convert("RGBA"))


def _still_to(c: Clip, n: int, ms: int) -> Clip:
    """Motion steps need frames: a still picture becomes n copies, an animation keeps its own frames."""
    if len(c.frames) == 1:
        c.frames = [c.frames[0].copy() for _ in range(n)]
        c.durations = [ms] * n
        c.loop = True
    return c


# ---------------------------------------------------------------- colour steps
def op_adjust(c, p, x):
    def f(a):
        h, lig, s = _hls(a[..., :3].astype(np.float32))
        b = p["brightness"]
        lig = lig * b if b <= 1 else lig + (1 - lig) * (b - 1)
        lig = np.clip((lig - 0.5) * p["contrast"] + 0.5, 0, 1)
        return _put_rgb(a, _from_hls(h + p["hue"] / 360, lig, np.clip(s * p["saturation"], 0, 1)))
    return c.map(f)


def op_tint(c, p, x):
    col, k = rgb(p["color"]), p["strength"]
    return c.map(lambda a: _put_rgb(a, a[..., :3] * (1 - k) + (col * (0.35 + 0.65 * _lum(a)[..., None] / 255)) * k))


def op_gradient_map(c, p, x):
    stops = np.stack([rgb(p["dark"]), rgb(p["mid"]), rgb(p["light"])])
    vals = np.concatenate([_lum(f)[_on(f)] for f in c.frames] or [np.zeros(1)])
    lo, hi = (np.percentile(vals, 2), np.percentile(vals, 98)) if len(vals) else (0, 255)
    lo, hi = (0, 255) if hi - lo < 24 else (lo, hi)
    keep_dark = p["keep_outline"]

    def f(a):
        lum = _lum(a)
        t = np.clip((lum - lo) / (hi - lo), 0, 1)
        out = np.stack([np.interp(t, [0, 0.5, 1], stops[:, i]) for i in range(3)], -1)
        k = p["strength"]
        out = a[..., :3] * (1 - k) + out * k
        if keep_dark:
            out = np.where((a[..., :3].max(-1) < 64)[..., None], a[..., :3], out)     # near-black only: dark reds are colour, not outline
        return _put_rgb(a, out)
    return c.map(f)


def op_palette_swap(c, p, x):
    m = p["map"] or {}
    pairs = [(rgb(k), rgb(v)) for k, v in m.items()]
    tol = p["tolerance"]

    def f(a):
        src = a[..., :3].astype(np.float32)
        out = src.copy()
        for frm, to in pairs:
            hit = np.abs(src - frm).max(-1) <= tol
            out[hit] = to + (src[hit] - frm)        # near shades keep their small difference
        return _put_rgb(a, out)
    return c.map(f)


def op_palette_limit(c, p, x):
    from .processing.frames import apply_palette, median_cut_palette
    pal = p["palette"] or None
    if p["asset"]:
        pal = median_cut_palette(to_images(x.clip(p["asset"])), p["colors"])
    if not pal:
        pal = median_cut_palette(to_images(c), p["colors"])
    x.info["palette"] = pal

    def f(a):
        out = np.asarray(apply_palette(Image.fromarray(a, "RGBA"), pal)).copy()
        if not c.pixel:
            out[..., 3] = a[..., 3]
        return out
    return c.map(f)


def op_opacity(c, p, x):
    def f(a):
        out = a.copy()
        out[..., 3] = np.rint(a[..., 3] * p["value"]).astype(np.uint8)
        return out
    return c.map(f)


def op_silhouette(c, p, x):
    col = rgb(p["color"]).astype(np.uint8)

    def f(a):
        out = a.copy()
        out[..., :3][_on(a)] = col
        return out
    return c.map(f)


# ---------------------------------------------------------------- shape steps
def op_scale(c, p, x):
    w, h = c.size
    k = p["factor"]
    nw, nh = round(w * k), round(h * k)
    if max(nw, nh) > MAX_SIDE:
        raise StudioError(f"The result would be {nw}×{nh}; the limit is {MAX_SIDE} px", code="bad_remix")
    px, py = c.pivot
    c.map(lambda a: _nn(a, nw, nh) if (c.pixel and k >= 1) else (_nn if c.pixel else _smooth)(a, nw, nh))
    if c.pixel and k != int(k):
        c.notes.append("uneven_scale")
    c.pivot = (min(nw - 1, int(px * k)), min(nh - 1, int(py * k)))
    return c


def op_flip(c, p, x):
    w, h = c.size
    if p["horizontal"]:
        c.map(lambda a: a[:, ::-1].copy())
        c.pivot = (w - 1 - c.pivot[0], c.pivot[1])
    if p["vertical"]:
        c.map(lambda a: a[::-1].copy())
        c.pivot = (c.pivot[0], h - 1 - c.pivot[1])
    return c


def _rotate(a, deg, pixel):
    im = Image.fromarray(a, "RGBA")
    if pixel:       # RotSprite-like: enlarge, rotate, sample back, so diagonals stay clean
        big = im.resize((im.width * 4, im.height * 4), Image.NEAREST).rotate(deg, Image.NEAREST)
        return np.asarray(big)[2::4, 2::4].copy()
    return np.asarray(im.convert("RGBa").rotate(deg, Image.BICUBIC).convert("RGBA")).copy()


def op_rotate(c, p, x):
    d = p["degrees"] % 360
    w, h = c.size
    if d in (90, 180, 270):
        k = int(d // 90)
        c.map(lambda a: np.rot90(a, k).copy())
        px, py = c.pivot
        c.pivot = {1: (py, w - 1 - px), 2: (w - 1 - px, h - 1 - py), 3: (h - 1 - py, px)}[k]
        return c
    side = math.ceil(math.hypot(w, h))
    pad(c, (side - w) // 2, (side - h) // 2, side - w - (side - w) // 2, side - h - (side - h) // 2)
    c.map(lambda a: _rotate(a, d, c.pixel))
    return op_trim(c, {"margin": 2}, x)


def op_trim(c, p, x):
    b = _bbox(c.frames)
    if not b:
        return c
    w, h = c.size
    m = p["margin"]
    return pad(c, m - b[0], m - b[1], b[2] + m - w, b[3] + m - h)


def op_canvas(c, p, x):
    w, h = c.size
    tw, th = p["width"] or w, p["height"] or h
    dx = (tw - w) // 2
    dy = {"bottom": th - h, "center": (th - h) // 2, "top": 0}[p["align"]]
    b = _bbox(c.frames)
    if b and (b[0] + dx < 0 or b[1] + dy < 0 or b[2] + dx > tw or b[3] + dy > th):
        c.notes.append("canvas_crops")
    return pad(c, dx, dy, tw - w - dx, th - h - dy)


def op_pixelate(c, p, x):
    k = p["block"]
    if k <= 1:
        return c
    w, h = c.size
    pad(c, 0, 0, -w % k, -h % k)
    w, h = c.size

    def f(a):
        q = a.reshape(h // k, k, w // k, k, 4).astype(np.float32)
        al = q[..., 3:4]
        s = (q[..., :3] * al).sum((1, 3)) / np.maximum(1, al.sum((1, 3)))
        on = al.mean((1, 3)) >= 110
        small = np.concatenate([s, np.where(on, 255, 0)], -1)
        small[~on[..., 0]] = 0
        return np.rint(small).astype(np.uint8)
    c.map(f)
    c.pivot = (min(w // k - 1, c.pivot[0] // k), min(h // k - 1, c.pivot[1] // k))
    c.pixel = True
    if p["keep_size"]:
        c.map(lambda a: a.repeat(k, 0).repeat(k, 1))
        c.pivot = (c.pivot[0] * k, c.pivot[1] * k)
    return c


def op_outline(c, p, x):
    n, col = p["width"], rgb(p["color"]).astype(np.uint8)
    _room(c, n + 1)

    def f(a):
        m = a[..., 3] > 127
        ring = _dilate(m, n, p["corners"]) & ~m
        out = a.copy()
        out[ring] = [*col, 255]
        return out
    return c.map(f)


def op_glow(c, p, x):
    n, col, k = p["width"], rgb(p["color"]).astype(np.uint8), p["strength"]
    _room(c, n + 1)
    bay = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]) + 0.5) / 16

    def f(a):
        m = a[..., 3] > 127
        out, prev = a.copy(), m
        h, w = m.shape
        dith = np.tile(bay, (h // 4 + 1, w // 4 + 1))[:h, :w]
        for i in range(n):
            nxt = _dilate(prev, 1, i % 2 == 1)
            ring, s = nxt & ~prev & (a[..., 3] < 128), k * (1 - i / n)
            if c.pixel:
                out[ring & (dith < s)] = [*col, 255]
            else:
                out[ring] = [*col, round(255 * s)]
            prev = nxt
        return out
    return c.map(f)


def op_shadow(c, p, x):
    dx, dy, col = p["dx"], p["dy"], rgb(p["color"]).astype(np.uint8)
    al = round(255 * p["opacity"])
    if p["ground"]:
        b = _bbox(c.frames)
        if not b:
            return c
        rx, ry = max(2, (b[2] - b[0]) * 0.38), max(1, (b[2] - b[0]) * 0.11)
        w, h = c.size
        pad(c, 0, 0, 0, max(0, math.ceil(c.pivot[1] + ry + 1) - h))
        w, h = c.size
        yy, xx = np.mgrid[:h, :w]
        mask = ((xx - c.pivot[0]) / rx) ** 2 + ((yy - c.pivot[1]) / ry) ** 2 <= 1

        def g(a):
            s = np.zeros_like(a)
            s[mask] = [*col, al]
            return _over(s, a)
        return c.map(g)
    w, h = c.size
    b = _bbox(c.frames)
    if b:
        pad(c, max(0, -(b[0] + dx)), max(0, -(b[1] + dy)), max(0, b[2] + dx - w), max(0, b[3] + dy - h))

    def f(a):
        s = _shift(a, dx, dy)
        s[..., :3] = col
        s[..., 3] = np.rint(s[..., 3] * p["opacity"]).astype(np.uint8)
        return _over(s, a)
    return c.map(f)


# ---------------------------------------------------------------- motion steps
def op_speed(c, p, x):
    c.durations = [max(10, round(d / p["factor"])) for d in c.durations]
    return c


def op_reverse(c, p, x):
    c.frames.reverse()
    c.durations.reverse()
    return c


def op_pingpong(c, p, x):
    if len(c.frames) > 2:
        c.frames += [f.copy() for f in c.frames[-2:0:-1]]
        c.durations += c.durations[-2:0:-1]
        c.loop = True
    return c


def op_frames(c, p, x):
    a, b = p["first"], p["last"] or len(c.frames)
    pick = list(range(a - 1, min(b, len(c.frames)), p["step"]))
    if not pick:
        raise StudioError(f"No frames left: this animation has {len(c.frames)} frames", code="bad_remix")
    c.durations = [sum(c.durations[i:min(i + p["step"], b)]) for i in pick] if p["keep_time"] else [c.durations[i] for i in pick]
    c.frames = [c.frames[i] for i in pick]
    return c


def op_bob(c, p, x):
    n, amp = p["frames"], p["amount"]
    _still_to(c, n, p["ms"])
    n = len(c.frames)
    b = _bbox(c.frames)
    w, h = c.size
    if b:
        pad(c, max(0, amp - b[0]) if p["direction"] == "sideways" else 0, max(0, amp - b[1]) if p["direction"] == "up-down" else 0,
            max(0, amp - (w - b[2])) if p["direction"] == "sideways" else 0, 0)
    for i in range(n):
        s = math.sin(2 * math.pi * i / n)
        dx, dy = (round(amp * s), 0) if p["direction"] == "sideways" else (0, -round(amp * (1 - math.cos(2 * math.pi * i / n)) / 2))
        c.frames[i] = _shift(c.frames[i], dx, dy)
    return c


def op_pulse(c, p, x):
    _still_to(c, p["frames"], p["ms"])
    n = len(c.frames)
    for i in range(n):
        k = p["amount"] * (1 - math.cos(2 * math.pi * i / n)) / 2
        a = c.frames[i]
        c.frames[i] = _put_rgb(a, a[..., :3] + (255 - a[..., :3].astype(np.float32)) * k if p["amount"] >= 0 else a[..., :3] * (1 + k))
    return c


def op_shake(c, p, x):
    _still_to(c, 6, 50)
    amp = p["amount"]
    _room(c, amp)
    pat = [(1, 0), (-1, 1), (1, -1), (-1, 0), (0, 1), (0, 0)]
    n = len(c.frames)
    for i in range(n):
        k = amp * (1 - i / n if p["fade"] else 1)
        dx, dy = pat[i % 6]
        c.frames[i] = _shift(c.frames[i], round(dx * k), round(dy * k))
    return c


def op_spin(c, p, x):
    n = p["frames"]
    a = c.frames[0]
    b = _bbox([a])
    if not b:
        return c
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    r = math.ceil(math.hypot(b[2] - b[0], b[3] - b[1]) / 2) + 1
    one = Clip([a], [100], c.pivot, True, c.pixel)
    w, h = one.size
    pad(one, math.ceil(r - cx), math.ceil(r - cy), math.ceil(r - (w - cx)), math.ceil(r - (h - cy)))
    s = -1 if p["clockwise"] else 1
    c.frames = [_rotate(one.frames[0], s * 360 * i / n, c.pixel) for i in range(n)]
    c.durations, c.pivot, c.loop = [p["ms"]] * n, one.pivot, True
    return c


def op_flash(c, p, x):
    col, k = rgb(p["color"]), p["strength"]
    n = len(c.frames)
    if n == 1:
        c.frames = [c.frames[0], c.frames[0].copy()]
        c.durations = [80, 120]
        n = 2
    for i in range(min(p["at"] - 1, n - 1), min(p["at"] - 1 + p["length"], n)):
        a = c.frames[i]
        c.frames[i] = _put_rgb(a, a[..., :3] * (1 - k) + col * k)
    return c


def op_fade(c, p, x):
    n = len(c.frames)
    if n == 1:
        _still_to(c, 6, 80)
        c.loop, n = False, 6
    rng = np.random.default_rng(7)
    h, w = c.frames[0].shape[:2]
    noise = rng.random((h, w))
    for i in range(n):
        t = 1 - i / max(1, n - 1) if p["direction"] == "out" else i / max(1, n - 1)
        a = c.frames[i].copy()
        if p["style"] == "dissolve":
            a[noise > t] = 0
        else:
            a[..., 3] = np.rint(a[..., 3] * t).astype(np.uint8)
        c.frames[i] = a
    # an entirely empty first / last frame is of no use in a game
    keep = [i for i in range(n) if _on(c.frames[i]).any()]
    if keep:
        c.frames, c.durations = [c.frames[i] for i in keep], [c.durations[i] for i in keep]
    return c


# ---------------------------------------------------------------- combining
def op_layer(c, p, x):
    """Put another asset over (or behind) this one. Both timelines are kept: a frame boundary of either starts a new frame."""
    o = x.clip(p["asset"])
    if p["scale"] != 1:
        o = op_scale(o, {"factor": p["scale"]}, x)
    if p["opacity"] < 1:
        o = op_opacity(o, {"value": p["opacity"]}, x)
    w, h = c.size
    ow, oh = o.size
    if p["align"] == "pivot":
        ox, oy = c.pivot[0] - o.pivot[0], c.pivot[1] - o.pivot[1]
    elif p["align"] == "center":
        b, ob = _bbox(c.frames) or (0, 0, w, h), _bbox(o.frames) or (0, 0, ow, oh)
        ox, oy = (b[0] + b[2] - ob[0] - ob[2]) // 2, (b[1] + b[3] - ob[1] - ob[3]) // 2
    else:
        ox = oy = 0
    ox, oy = ox + p["dx"], oy + p["dy"]
    ob = _bbox(o.frames) or (0, 0, 1, 1)        # grow for the visible part only
    pl, pt = max(0, -(ox + ob[0])), max(0, -(oy + ob[1]))
    pad(c, pl, pt, max(0, ox + ob[2] - w), max(0, oy + ob[3] - h))
    ox, oy = ox + pl, oy + pt
    w, h = c.size
    pad(o, ox, oy, w - ox - ow, h - oy - oh)

    def marks(d, off=0):
        t, out = off, []
        for v in d:
            out.append(t)
            t += v
        return out, t
    base_t, base_end = marks(c.durations)
    start = p["start_ms"]
    lay_t, lay_end = marks(o.durations, start)
    span = lay_end - start
    still_base, still_lay = len(c.frames) == 1, len(o.frames) == 1
    if still_base and not still_lay:
        base_end = lay_end
    repeat = p["repeat"] and not still_lay
    cuts = set(base_t) | ({t for t in lay_t if t < base_end} if not still_lay else set())
    if not still_lay and not repeat and lay_end < base_end:
        cuts.add(lay_end)
    if start and start < base_end:
        cuts.add(start)
    if repeat:
        k = 1
        while start + k * span < base_end:
            cuts |= {t + k * span for t in lay_t if t + k * span < base_end}
            k += 1
    cuts = sorted(cuts)
    merged = []                     # frames under 12 ms are joined with the next one
    for t in cuts:
        if merged and t - merged[-1] < 12:
            continue
        merged.append(t)
    if len(merged) > MAX_FRAMES:
        raise StudioError(f"The combined animation would have {len(merged)} frames (limit {MAX_FRAMES}); match the speeds first", code="bad_remix")

    def at(clip, ts, t, end):
        i = 0
        for j, v in enumerate(ts):
            if v <= t:
                i = j
        return clip.frames[i]
    frames, durs = [], []
    for i, t in enumerate(merged):
        a = at(c, base_t, t, base_end)
        lt = t - start
        if repeat and lt >= 0:
            lt %= span
        vis = still_lay and lt >= 0 or 0 <= lt < span
        if vis:
            top = at(o, [v - start for v in lay_t], lt, span)
            a = _over(a, top, p["blend"]) if p["place"] == "front" else _over(top, a, "normal")
        frames.append(a.copy())
        durs.append((merged[i + 1] if i + 1 < len(merged) else base_end) - t)
    c.frames, c.durations = frames, [max(10, int(d)) for d in durs]
    if still_base and not still_lay:
        c.loop = o.loop
    return c


def op_append(c, p, x):
    o = x.clip(p["asset"])
    ax, ay = c.pivot[0] - o.pivot[0], c.pivot[1] - o.pivot[1]
    w, h = c.size
    ow, oh = o.size
    pl, pt = max(0, -ax), max(0, -ay)
    pad(c, pl, pt, max(0, ax + ow - w), max(0, ay + oh - h))
    ax, ay = ax + pl, ay + pt
    w, h = c.size
    pad(o, ax, ay, w - ax - ow, h - ay - oh)
    if len(c.frames) + len(o.frames) > MAX_FRAMES:
        raise StudioError(f"Too many frames together (limit {MAX_FRAMES})", code="bad_remix")
    c.frames += o.frames
    c.durations += o.durations
    c.loop = o.loop
    return c


def op_cutout(c, p, x):
    """Keep only what overlaps the other asset's shape (or, inverted, cut that shape out)."""
    o = x.clip(p["asset"])
    if p["fit"]:
        b, ob = _bbox(c.frames), _bbox(o.frames)
        if b and ob:
            m = o.frames[0][ob[1]:ob[3], ob[0]:ob[2]]
            m = _nn(m, b[2] - b[0], b[3] - b[1])
            full = np.zeros_like(c.frames[0])
            full[b[1]:b[3], b[0]:b[2]] = m
            o.frames = [full]
    else:
        w, h = c.size
        ow, oh = o.size
        ax, ay = c.pivot[0] - o.pivot[0], c.pivot[1] - o.pivot[1]
        pad(o, ax, ay, w - ax - ow, h - ay - oh)
    for i, a in enumerate(c.frames):
        m = o.frames[i % len(o.frames)][..., 3] > 127
        a = a.copy()
        a[m if p["invert"] else ~m] = 0
        c.frames[i] = a
    return c


# ---------------------------------------------------------------- step table
def P(key, label, zh, type_="float", default=0, lo=None, hi=None, step=None, choices=None, zh_choices=None, help_="", help_zh=""):
    return {"key": key, "label": label, "label_zh": zh, "type": type_, "default": default,
            **({"min": lo, "max": hi, "step": step} if lo is not None else {}),
            **({"choices": choices, "choices_zh": zh_choices or choices} if choices else {}),
            **({"help": help_, "help_zh": help_zh} if help_ else {})}


@dataclass
class OpDef:
    id: str
    group: str
    label: str
    zh: str
    fn: Callable
    params: list


GROUPS = {"colour": ("Colour", "颜色"), "shape": ("Shape", "形状"), "motion": ("Motion", "动态"), "combine": ("Combine", "组合")}
_A = lambda: P("asset", "Asset", "素材", "asset", "")  # noqa: E731
OPS: dict[str, OpDef] = {o.id: o for o in [
    OpDef("adjust", "colour", "Hue / saturation / brightness", "色相 / 饱和度 / 亮度", op_adjust, [
        P("hue", "Hue", "色相", default=0, lo=-180, hi=180, step=5), P("saturation", "Saturation", "饱和度", default=1, lo=0, hi=2, step=0.05),
        P("brightness", "Brightness", "亮度", default=1, lo=0.3, hi=1.7, step=0.05), P("contrast", "Contrast", "对比度", default=1, lo=0.4, hi=2, step=0.05)]),
    OpDef("gradient_map", "colour", "New colour scheme (3 tones)", "三段配色替换", op_gradient_map, [
        P("dark", "Shadows", "暗部", "color", "#3a0d12"), P("mid", "Middle", "中间调", "color", "#d8481f"), P("light", "Highlights", "亮部", "color", "#ffe28a"),
        P("strength", "Strength", "强度", default=1, lo=0.1, hi=1, step=0.05), P("keep_outline", "Keep dark outlines", "保留深色描边", "bool", True)]),
    OpDef("tint", "colour", "Tint", "染色", op_tint, [P("color", "Colour", "颜色", "color", "#5b9dff"), P("strength", "Strength", "强度", default=0.4, lo=0, hi=1, step=0.05)]),
    OpDef("palette_swap", "colour", "Replace single colours", "逐色替换", op_palette_swap, [
        P("map", "Colours", "颜色对应", "palette_map", {}), P("tolerance", "Tolerance", "容差", "int", 6, 0, 60, 1)]),
    OpDef("palette_limit", "colour", "Limit / borrow a palette", "限制 / 借用调色板", op_palette_limit, [
        P("colors", "Colours", "颜色数", "int", 16, 2, 64, 1), P("asset", "Take the palette from", "调色板取自", "asset", ""), P("palette", "Fixed palette", "固定调色板", "palette", [])]),
    OpDef("opacity", "colour", "Opacity", "不透明度", op_opacity, [P("value", "Opacity", "不透明度", default=0.6, lo=0.05, hi=1, step=0.05)]),
    OpDef("silhouette", "colour", "Silhouette", "剪影", op_silhouette, [P("color", "Colour", "颜色", "color", "#1b1e27")]),
    OpDef("outline", "shape", "Outline", "描边", op_outline, [P("width", "Width", "粗细", "int", 1, 1, 6, 1), P("color", "Colour", "颜色", "color", "#14101e"), P("corners", "Fill corners", "填满转角", "bool", False)]),
    OpDef("glow", "shape", "Glow", "外发光", op_glow, [P("width", "Width", "范围", "int", 3, 1, 12, 1), P("color", "Colour", "颜色", "color", "#ffd75e"), P("strength", "Strength", "强度", default=0.8, lo=0.1, hi=1, step=0.05)]),
    OpDef("shadow", "shape", "Shadow", "阴影", op_shadow, [
        P("ground", "Oval on the ground", "地面椭圆影", "bool", True), P("dx", "Offset x", "水平偏移", "int", 2, -32, 32, 1), P("dy", "Offset y", "垂直偏移", "int", 2, -32, 32, 1),
        P("color", "Colour", "颜色", "color", "#0b0d12"), P("opacity", "Opacity", "不透明度", default=0.45, lo=0.05, hi=1, step=0.05)]),
    OpDef("scale", "shape", "Resize", "缩放", op_scale, [P("factor", "Factor", "倍数", default=2, lo=0.25, hi=8, step=0.25)]),
    OpDef("flip", "shape", "Mirror", "镜像", op_flip, [P("horizontal", "Left ↔ right", "左右", "bool", True), P("vertical", "Up ↔ down", "上下", "bool", False)]),
    OpDef("rotate", "shape", "Rotate", "旋转", op_rotate, [P("degrees", "Degrees", "角度", "int", 90, 0, 355, 5)]),
    OpDef("trim", "shape", "Trim empty border", "裁掉空白边", op_trim, [P("margin", "Keep margin", "保留边距", "int", 2, 0, 64, 1)]),
    OpDef("canvas", "shape", "Canvas size", "画布尺寸", op_canvas, [
        P("width", "Width (0 = keep)", "宽（0 = 不变）", "int", 64, 0, 1024, 1), P("height", "Height (0 = keep)", "高（0 = 不变）", "int", 64, 0, 1024, 1),
        P("align", "Keep in place", "对齐", "enum", "bottom", choices=["bottom", "center", "top"], zh_choices=["底部", "居中", "顶部"])]),
    OpDef("pixelate", "shape", "Pixelate", "像素化", op_pixelate, [P("block", "Pixel size", "像素块", "int", 2, 1, 16, 1), P("keep_size", "Keep the picture size", "保持图片尺寸", "bool", False)]),
    OpDef("speed", "motion", "Speed", "速度", op_speed, [P("factor", "Factor", "倍数", default=1.5, lo=0.25, hi=4, step=0.05)]),
    OpDef("reverse", "motion", "Play backwards", "倒放", op_reverse, []),
    OpDef("pingpong", "motion", "Back and forth", "往返播放", op_pingpong, []),
    OpDef("frames", "motion", "Choose frames", "选取帧", op_frames, [
        P("first", "From", "从", "int", 1, 1, 128, 1), P("last", "To (0 = end)", "到（0 = 末尾）", "int", 0, 0, 128, 1), P("step", "Every nth", "每隔几帧", "int", 1, 1, 8, 1),
        P("keep_time", "Keep the total time", "保持总时长", "bool", True)]),
    OpDef("bob", "motion", "Float", "漂浮", op_bob, [
        P("amount", "Pixels", "幅度（像素）", "int", 2, 1, 24, 1), P("direction", "Direction", "方向", "enum", "up-down", choices=["up-down", "sideways"], zh_choices=["上下", "左右"]),
        P("frames", "Frames (still picture)", "帧数（静态图）", "int", 8, 2, 24, 1), P("ms", "Frame time", "每帧毫秒", "int", 100, 20, 500, 10)]),
    OpDef("pulse", "motion", "Shine pulse", "明暗呼吸", op_pulse, [
        P("amount", "Strength", "强度", default=0.4, lo=-0.8, hi=0.9, step=0.05), P("frames", "Frames (still picture)", "帧数（静态图）", "int", 8, 2, 24, 1), P("ms", "Frame time", "每帧毫秒", "int", 90, 20, 500, 10)]),
    OpDef("spin", "motion", "Spin", "自转", op_spin, [P("frames", "Frames", "帧数", "int", 8, 2, 32, 1), P("ms", "Frame time", "每帧毫秒", "int", 60, 20, 500, 10), P("clockwise", "Clockwise", "顺时针", "bool", True)]),
    OpDef("shake", "motion", "Shake", "抖动", op_shake, [P("amount", "Pixels", "幅度（像素）", "int", 2, 1, 16, 1), P("fade", "Calm down", "逐渐平息", "bool", True)]),
    OpDef("flash", "motion", "Flash", "闪白 / 闪色", op_flash, [
        P("color", "Colour", "颜色", "color", "#ffffff"), P("at", "At frame", "第几帧", "int", 1, 1, 128, 1), P("length", "Frames", "持续帧数", "int", 1, 1, 16, 1), P("strength", "Strength", "强度", default=0.85, lo=0.1, hi=1, step=0.05)]),
    OpDef("fade", "motion", "Fade / dissolve", "淡入淡出 / 消散", op_fade, [
        P("direction", "Direction", "方向", "enum", "out", choices=["out", "in"], zh_choices=["消失", "出现"]), P("style", "Style", "方式", "enum", "dissolve", choices=["dissolve", "fade"], zh_choices=["像素消散", "透明渐变"])]),
    OpDef("layer", "combine", "Add a layer", "叠加素材", op_layer, [
        _A(), P("place", "Place", "位置", "enum", "front", choices=["front", "behind"], zh_choices=["在前面", "在后面"]),
        P("align", "Align by", "对齐方式", "enum", "center", choices=["pivot", "center", "corner"], zh_choices=["锚点", "居中", "左上角"]),
        P("dx", "Move x", "水平移动", "int", 0, -256, 256, 1), P("dy", "Move y", "垂直移动", "int", 0, -256, 256, 1), P("scale", "Size", "大小", default=1, lo=0.25, hi=4, step=0.25),
        P("opacity", "Opacity", "不透明度", default=1, lo=0.05, hi=1, step=0.05), P("blend", "Blend", "混合", "enum", "normal", choices=["normal", "add", "screen", "multiply"], zh_choices=["正常", "发光叠加", "滤色", "正片叠底"]),
        P("start_ms", "Starts at (ms)", "开始时间（毫秒）", "int", 0, 0, 10000, 10), P("repeat", "Repeat to the end", "循环到结束", "bool", True)]),
    OpDef("append", "combine", "Play another one after it", "后接动画", op_append, [_A()]),
    OpDef("cutout", "combine", "Cut to a shape", "按形状裁切", op_cutout, [_A(), P("fit", "Stretch the shape to fit", "拉伸到同样大小", "bool", True), P("invert", "Cut the shape out", "反向（挖空）", "bool", False)]),
]}


def describe_ops() -> dict:
    return {"groups": [{"id": k, "label": v[0], "label_zh": v[1]} for k, v in GROUPS.items()],
            "ops": [{"id": o.id, "group": o.group, "label": o.label, "label_zh": o.zh, "params": o.params} for o in OPS.values()]}


def _check(spec: dict, v, op: str):
    t, name = spec["type"], f"{op}.{spec['key']}"
    if v is None:
        return copy.deepcopy(spec["default"])
    bad = StudioError(f"{name}: {v!r} is not valid", code="bad_remix")
    if t in ("float", "int"):
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise bad from None
        if not math.isfinite(v) or "min" in spec and not spec["min"] <= v <= spec["max"]:
            raise StudioError(f"{name} must be between {spec['min']} and {spec['max']}", code="bad_remix")
        return int(round(v)) if t == "int" else v
    if t == "bool":
        return bool(v)
    if t == "color":
        if not HEX.match(str(v)):
            raise bad
        return str(v).lower()
    if t == "enum":
        if v not in spec["choices"]:
            raise StudioError(f"{name} must be one of {spec['choices']}", code="bad_remix")
        return v
    if t == "palette":
        if not isinstance(v, list) or len(v) > 256 or not all(HEX.match(str(c)) for c in v):
            raise bad
        return [c.lower() for c in v]
    if t == "palette_map":
        if not isinstance(v, dict) or len(v) > 256 or not all(HEX.match(str(k)) and HEX.match(str(c)) for k, c in v.items()):
            raise bad
        return {k.lower(): c.lower() for k, c in v.items()}
    return str(v)[:80]      # asset id


def normalize_chain(chain) -> list[dict]:
    """Validate a chain and fill in defaults. Unknown steps or parameters are errors."""
    if not isinstance(chain, list):
        raise StudioError("chain must be a list of steps", code="bad_remix")
    if len(chain) > MAX_STEPS:
        raise StudioError(f"At most {MAX_STEPS} steps", code="bad_remix")
    out = []
    for i, st in enumerate(chain):
        o = OPS.get((st or {}).get("op")) if isinstance(st, dict) else None
        if not o:
            raise StudioError(f"Step {i + 1}: unknown step {st.get('op') if isinstance(st, dict) else st!r}. Available: {sorted(OPS)}", code="bad_remix")
        extra = set(st) - {"op", "off"} - {p["key"] for p in o.params}
        if extra:
            raise StudioError(f"Step {i + 1} ({o.id}): unknown parameters {sorted(extra)}", code="bad_remix")
        s = {"op": o.id, **{p["key"]: _check(p, st.get(p["key"]), o.id) for p in o.params}}
        if st.get("off"):
            s["off"] = True
        out.append(s)
    return out


class Context:
    """What a step may ask for: other assets (as clips) and a place for findings."""

    def __init__(self, load: Callable[[str], Clip]):
        self._load, self.info, self.used = load, {}, []

    def clip(self, aid: str) -> Clip:
        if not aid:
            raise StudioError("Choose an asset for this step", code="remix_asset_missing")
        if aid not in self.used:
            self.used.append(aid)
        return copy.deepcopy(self._load(aid))


def apply_chain(c: Clip, chain: list[dict], ctx: Context) -> Clip:
    for i, st in enumerate(chain):
        if st.get("off"):
            continue
        o = OPS[st["op"]]
        try:
            c = o.fn(c, st, ctx)
        except StudioError as e:
            raise StudioError(f"Step {i + 1} ({o.label}): {e}", code=e.code) from None
        if len(c.frames) > MAX_FRAMES:
            raise StudioError(f"Step {i + 1} ({o.label}): {len(c.frames)} frames; the limit is {MAX_FRAMES}", code="bad_remix")
    return c


def palette_of(c: Clip, limit: int = 24) -> list[str]:
    """Most used colours, for the single-colour step."""
    px = np.concatenate([f[f[..., 3] > 127][:, :3] for f in c.frames[:: max(1, len(c.frames) // 6)]] or [np.zeros((0, 3), np.uint8)])
    if not len(px):
        return []
    v, n = np.unique(px.astype(np.uint32) @ np.array([65536, 256, 1], np.uint32), return_counts=True)
    return ["#%06x" % int(x) for x in v[np.argsort(-n)][:limit]]


# ---------------------------------------------------------------- ready-made looks
def _g(dark, mid, light, **kw):
    return {"op": "gradient_map", "dark": dark, "mid": mid, "light": light, **kw}


PRESETS = [
    {"id": "fire", "group": "element", "name": "Fire", "name_zh": "火", "chain": [_g("#4a0d0a", "#e2501c", "#ffe58a")]},
    {"id": "ice", "group": "element", "name": "Ice", "name_zh": "冰", "chain": [_g("#12305e", "#3f9be0", "#e4fbff")]},
    {"id": "poison", "group": "element", "name": "Poison", "name_zh": "毒", "chain": [_g("#1b3312", "#5fae2a", "#e2ff8c")]},
    {"id": "lightning", "group": "element", "name": "Lightning", "name_zh": "雷", "chain": [_g("#2b1a63", "#7d6bff", "#fff9b8")]},
    {"id": "holy", "group": "element", "name": "Holy", "name_zh": "圣", "chain": [_g("#7a4a12", "#f0b93a", "#fffbe0")]},
    {"id": "shadow", "group": "element", "name": "Shadow", "name_zh": "暗", "chain": [_g("#120a1e", "#5a2b86", "#d9a2ff")]},
    {"id": "common", "group": "rarity", "name": "Common", "name_zh": "普通", "chain": [{"op": "outline", "color": "#8b93a1"}]},
    {"id": "rare", "group": "rarity", "name": "Rare", "name_zh": "稀有", "chain": [{"op": "outline", "color": "#2f7de0"}, {"op": "glow", "color": "#5fb0ff", "width": 2}]},
    {"id": "epic", "group": "rarity", "name": "Epic", "name_zh": "史诗", "chain": [{"op": "outline", "color": "#7b35c9"}, {"op": "glow", "color": "#c27bff", "width": 3}]},
    {"id": "legendary", "group": "rarity", "name": "Legendary", "name_zh": "传说", "chain": [{"op": "outline", "color": "#b8690f"}, {"op": "glow", "color": "#ffc24a", "width": 4}, {"op": "pulse", "amount": 0.35}]},
    {"id": "elite", "group": "state", "name": "Elite enemy", "name_zh": "精英怪", "chain": [{"op": "adjust", "hue": -30, "saturation": 1.3, "contrast": 1.15}, {"op": "outline", "color": "#d4252a"}]},
    {"id": "hurt", "group": "state", "name": "Hit flash", "name_zh": "受击闪白", "chain": [{"op": "flash"}, {"op": "shake", "amount": 2}]},
    {"id": "frozen", "group": "state", "name": "Frozen", "name_zh": "冻结", "chain": [{"op": "frames", "first": 1, "last": 1}, {"op": "tint", "color": "#8fd8ff", "strength": 0.65}, {"op": "outline", "color": "#d8f6ff"}]},
    {"id": "ghost", "group": "state", "name": "Ghost", "name_zh": "幽灵", "chain": [{"op": "tint", "color": "#9fe8ff", "strength": 0.7}, {"op": "opacity", "value": 0.55}, {"op": "bob", "amount": 2}]},
    {"id": "vanish", "group": "state", "name": "Dissolve", "name_zh": "消散", "chain": [{"op": "fade"}]},
    {"id": "disabled", "group": "ui", "name": "Disabled", "name_zh": "不可用", "chain": [{"op": "adjust", "saturation": 0, "brightness": 0.7}]},
    {"id": "selected", "group": "ui", "name": "Selected", "name_zh": "选中", "chain": [{"op": "outline", "color": "#ffffff"}, {"op": "adjust", "brightness": 1.12}]},
    {"id": "locked", "group": "ui", "name": "Locked (silhouette)", "name_zh": "未解锁剪影", "chain": [{"op": "silhouette"}]},
    {"id": "pickup", "group": "ui", "name": "Floating pickup", "name_zh": "掉落物漂浮", "chain": [{"op": "bob", "amount": 3}, {"op": "shadow"}]},
    {"id": "coin", "group": "ui", "name": "Shiny", "name_zh": "闪光", "chain": [{"op": "pulse", "amount": 0.5}]},
]
PRESET_GROUPS = {"element": ("Elements", "元素"), "rarity": ("Rarity", "品质"), "state": ("States", "状态"), "ui": ("UI & items", "界面与道具"), "mine": ("Mine", "我的")}
