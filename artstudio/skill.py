"""Skill composer: new skills out of existing ones ("lightning strikes, the ground turns to lava").

A skill is a small timeline: ``{"clips": [...], "step": 60, "loop": false, ...}``. Every clip shows one source — a Pixel Forge
builder with parameters, or any animation of the project — at a time, a place and with an entrance and an exit. (0, 0) is the
point the skill aims at; clips are placed by their anchor (where a bolt hits, the centre of a circle on the ground).
``RECIPES`` turn two sources A and B into such a timeline, so people and agents start from "A strikes, then B spreads" and
only touch the clips when they want to. Deterministic and offline; the timeline is stored with the asset and can be changed later.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
from collections import OrderedDict

import numpy as np

from . import remix
from .animation import create_animation_asset
from .qa import check_asset
from .util import StudioError, now

MAX_CLIPS, MAX_FRAMES, MAX_SIDE, MAX_MS = 12, 96, 640, 12000
BAYER = np.array([[0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26], [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
                  [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25], [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]], np.float32) / 64

# builder → where it aims (fraction of its picture; None = its own pivot), when it hits (ms) and how it is normally used
META = {
    "fireball": ((.5, .5), None, "projectile"), "sword_slash": ((.5, .5), 210, "swing"), "heal": ((.5, .72), 0, "around"), "buff_aura": ((.5, .72), 0, "around"),
    "lightning_strike": ((.5, .83), 160, "strike"), "shield_barrier": ((.5, .5), 210, "around"), "frost_nova": ((.5, .66), 100, "burst"),
    "poison_cloud": ((.5, .6), 0, "cloud"), "lava_burn": (None, 200, "ground"), "meteor": (None, 270, "strike"), "fire_pillar": (None, 150, "burst"),
    "earth_spike": (None, 140, "burst"), "whirlpool": (None, 0, "ground"), "gale": (None, 0, "around"), "ice_field": (None, 120, "ground"),
    "holy_judgment": (None, 200, "strike"), "dark_vortex": (None, 0, "ground"), "life_drain": (None, 160, "around"),
}
EASE = {"linear": lambda t: t, "in": lambda t: t * t, "out": lambda t: 1 - (1 - t) ** 2, "both": lambda t: t * t * (3 - 2 * t)}
# clip field → (type, default, low, high)
FIELDS = {
    "start": ("int", 0, 0, MAX_MS), "length": ("int", 0, 0, MAX_MS), "x": ("int", 0, -400, 400), "y": ("int", 0, -400, 400),
    "to_x": ("int?", None, -400, 400), "to_y": ("int?", None, -400, 400), "scale": ("float", 1.0, .25, 4), "rotate": ("int", 0, -360, 360),
    "speed": ("float", 1.0, .25, 4), "fade_in": ("int", 0, 0, 4000), "fade_out": ("int", 0, 0, 4000), "grow": ("int", 0, 0, 4000),
    "become_ms": ("int", 0, 0, 4000), "layer": ("int", 0, -9, 9), "opacity": ("float", 1.0, .05, 1), "trail": ("int", 0, 0, 6),
}
CHOICES = {"ease": ("linear", "in", "out", "both"), "blend": ("normal", "add", "screen"), "fade": ("dissolve", "soft")}


def _num(name, v, kind, lo, hi):
    if v in (None, "") and kind.endswith("?"):
        return None
    try:
        v = float(v)
        if not math.isfinite(v):
            raise ValueError
    except (TypeError, ValueError):
        raise StudioError(f"{name} must be a number", code="bad_skill") from None
    if not lo <= v <= hi:
        raise StudioError(f"{name} must be between {lo:g} and {hi:g}", code="bad_skill")
    return round(v, 3) if kind == "float" else int(round(v))


def normalize(spec: dict) -> dict:
    """Checked copy with defaults filled in. Clip ids are kept, so the editor and stored skills stay stable."""
    if not isinstance(spec, dict) or not isinstance(spec.get("clips"), list) or not spec["clips"]:
        raise StudioError("A skill needs at least one clip", code="bad_skill")
    if len(spec["clips"]) > MAX_CLIPS:
        raise StudioError(f"A skill can have up to {MAX_CLIPS} clips", code="bad_skill")
    unknown = set(spec) - {"clips", "step", "loop", "shake", "hit", "margin", "recipe"}
    if unknown:
        raise StudioError(f"Unknown skill setting {sorted(unknown)}", code="bad_skill")
    out = {"clips": [], "step": _num("step", spec.get("step") or 60, "int", 30, 200), "loop": bool(spec.get("loop")),
           "shake": _num("shake", spec.get("shake") or 0, "int", 0, 8), "hit": _num("hit", spec.get("hit"), "int?", 0, MAX_MS),
           "margin": _num("margin", 2 if spec.get("margin") is None else spec["margin"], "int", 0, 64)}
    if spec.get("recipe"):
        out["recipe"] = json.loads(json.dumps(spec["recipe"]))
    ids = set()
    for i, c in enumerate(spec["clips"]):
        where = f"Clip {i + 1}"
        if not isinstance(c, dict):
            raise StudioError(f"{where} must be an object", code="bad_skill")
        bad = set(c) - set(FIELDS) - set(CHOICES) - {"id", "source", "flip", "repeat", "look", "become", "off", "label"}
        if bad:
            raise StudioError(f"{where}: unknown field {sorted(bad)}; known: {sorted([*FIELDS, *CHOICES, 'id', 'source', 'flip', 'repeat', 'look', 'become', 'off', 'label'])}", code="bad_skill")
        src = c.get("source") or {}
        if bool(src.get("builder")) == bool(src.get("asset")):
            raise StudioError(f"{where}: source needs either builder or asset", code="bad_skill")
        n = {"id": str(c.get("id") or f"c{i + 1}")[:24], "source": {"asset": str(src["asset"])} if src.get("asset") else
             {"builder": str(src["builder"]), "params": dict(src.get("params") or {}), **({"edits": src["edits"]} if src.get("edits") else {})}}
        while n["id"] in ids:
            n["id"] += "x"
        ids.add(n["id"])
        for k, (kind, d, lo, hi) in FIELDS.items():
            n[k] = _num(f"{where}: {k}", c.get(k, d) if c.get(k) is not None else d, kind, lo, hi)
        for k, ch in CHOICES.items():
            n[k] = c.get(k) or ch[0]
            if n[k] not in ch:
                raise StudioError(f"{where}: {k} must be one of {list(ch)}", code="bad_skill")
        n["flip"], n["off"] = bool(c.get("flip")), bool(c.get("off"))
        # null = play its own length once; true = repeat until `length` is over
        n["repeat"] = None if c.get("repeat") is None else bool(c["repeat"])
        n["look"] = remix.normalize_chain(c["look"]) if isinstance(c.get("look"), list) else (str(c["look"]) if c.get("look") else None)
        n["become"] = str(c["become"]) if c.get("become") else None
        if c.get("label"):
            n["label"] = str(c["label"])[:60]
        out["clips"].append(n)
    for n in out["clips"]:
        if n["become"] and (n["become"] == n["id"] or n["become"] not in ids):
            raise StudioError(f"Clip {n['id']}: become must name another clip", code="bad_skill")
    if all(n["off"] for n in out["clips"]):
        raise StudioError("All clips are switched off", code="bad_skill")
    return out


# ---------------------------------------------------------------- pictures
def ramp(clip: remix.Clip, n: int = 24) -> np.ndarray:
    """Colours of a clip from dark to bright: what another clip "turns into"."""
    px = np.concatenate([f[f[..., 3] > 127][:, :3] for f in clip.frames[:: max(1, len(clip.frames) // 6)]]).astype(np.float32)
    px = px[np.argsort(px @ np.array([.299, .587, .114], np.float32), kind="stable")]
    return px[np.linspace(len(px) * .05, len(px) - 1, n).astype(int)]


def recolour(a, colours, amount):
    lum = (a[..., :3].astype(np.float32) @ np.array([.299, .587, .114], np.float32)) / 255
    new = colours[np.clip((lum * (len(colours) - 1)).round().astype(int), 0, len(colours) - 1)]
    out = a.copy()
    on = a[..., 3] > 0
    # whole pixels change one after another (ordered pattern): no muddy in-between colours
    h, w = on.shape
    on &= np.tile(BAYER.T, (h // 8 + 1, w // 8 + 1))[:h, :w] < amount
    out[..., :3][on] = new[on].astype(np.uint8)
    return out


def thin(a, t, soft):
    """t = 1 full … 0 gone."""
    if t >= 1:
        return a
    out = a.copy()
    if soft:
        out[..., 3] = np.rint(a[..., 3] * max(0, t)).astype(np.uint8)
    else:
        h, w = a.shape[:2]
        out[np.tile(BAYER, (h // 8 + 1, w // 8 + 1))[:h, :w] >= t] = 0
    return out


class _Track:
    """One prepared clip: transformed frames, anchor and timing."""

    def __init__(self, c: dict, clip: remix.Clip, hit: int | None):
        self.c, self.clip = c, clip
        ends = np.cumsum([max(10, d / c["speed"]) for d in clip.durations])
        self.ends, self.natural = ends, float(ends[-1])
        rep = clip.loop if c["repeat"] is None else c["repeat"]
        self.repeat = bool(rep)
        self.length = c["length"] or self.natural
        if not self.repeat:
            self.length = min(self.length, self.natural) if len(clip.frames) > 1 else self.length
        self.hit = c["start"] + (min(self.length, hit / c["speed"]) if hit is not None else self.length if c["to_x"] is not None or c["to_y"] is not None else 0)
        self.end = c["start"] + self.length

    def index(self, t):
        t = t % self.natural if self.repeat else min(t, self.natural - 1e-3)
        return min(len(self.ends) - 1, int(np.searchsorted(self.ends, t, side="right")))

    def place(self, t):
        c = self.c
        k = EASE[c["ease"]](min(1, max(0, t / max(1, self.length))))
        x = c["x"] + ((c["to_x"] if c["to_x"] is not None else c["x"]) - c["x"]) * k
        y = c["y"] + ((c["to_y"] if c["to_y"] is not None else c["y"]) - c["y"]) * k
        return round(x), round(y)

    def picture(self, t, targets):
        c = self.c
        a = self.clip.frames[self.index(t)]
        if c["become"] and c["become_ms"] and self.length - t < c["become_ms"]:
            a = recolour(a, targets[c["become"]], 1.15 * (1 - (self.length - t) / c["become_ms"]) + .1)
        if c["grow"] and t < c["grow"]:
            h, w = a.shape[:2]
            yy, xx = np.mgrid[0:h, 0:w]
            px, py = self.clip.pivot
            far = max(math.hypot(max(px, w - px), max(py, h - py)), 1)
            d = np.hypot(xx - px, yy - py) / far + (np.tile(BAYER, (h // 8 + 1, w // 8 + 1))[:h, :w] - .5) * .18
            a = a.copy()
            a[d > (t + 30) / c["grow"] * 1.05] = 0
        f = 1.0
        if c["fade_in"]:
            f = min(f, (t + 20) / c["fade_in"])
        if c["fade_out"]:
            f = min(f, (self.length - t) / c["fade_out"])
        a = thin(a, f, c["fade"] == "soft")
        if c["opacity"] < 1:
            a = thin(a, c["opacity"], True)
        return a


def render(spec: dict, load) -> tuple[remix.Clip, dict]:
    """load(source) → (Clip with its anchor as pivot, hit ms or None). Returns the finished clip and facts for the editor."""
    tracks = []
    for c in spec["clips"]:
        if c["off"]:
            continue
        clip, hit = load(c)
        if not any((f[..., 3] > 0).any() for f in clip.frames):
            raise StudioError(f"Clip {c['id']} is empty", code="bad_skill")
        tracks.append(_Track(c, clip, hit))
    targets = {}
    for tr in tracks:
        if tr.c["become"]:
            goal = next((x for x in tracks if x.c["id"] == tr.c["become"]), None)
            if goal is None:
                tr.c = {**tr.c, "become": None}
            else:
                targets[tr.c["become"]] = ramp(goal.clip)
    total = max(tr.end for tr in tracks)
    if total > MAX_MS:
        raise StudioError(f"The skill would last {total / 1000:.1f} s; the limit is {MAX_MS / 1000:.0f} s", code="bad_skill")
    notes, step = [], spec["step"]
    if total / step > MAX_FRAMES:
        step = math.ceil(total / MAX_FRAMES)
        notes.append("fewer_frames")
    times = np.arange(0, max(1, math.ceil(total / step))) * step
    order = sorted(range(len(tracks)), key=lambda i: (tracks[i].c["layer"], i))
    x0 = y0 = 10 ** 6
    x1 = y1 = -10 ** 6
    for tr in tracks:
        b = remix._bbox(tr.clip.frames)
        for t in times:
            lt = t - tr.c["start"]
            if 0 <= lt < tr.length:
                x, y = tr.place(lt)
                px, py = tr.clip.pivot
                x0, y0, x1, y1 = min(x0, x - px + b[0]), min(y0, y - py + b[1]), max(x1, x - px + b[2]), max(y1, y - py + b[3])
    if x1 < x0:
        raise StudioError("Nothing is visible in this skill", code="bad_skill")
    m = spec["margin"] + spec["shake"]
    x0, y0, x1, y1 = min(x0, 0) - m, min(y0, 0) - m, max(x1, 1) + m, max(y1, 1) + m
    w, h = x1 - x0, y1 - y0
    if max(w, h) > MAX_SIDE:
        raise StudioError(f"The skill would be {w}×{h} px; the limit is {MAX_SIDE}. Make it smaller or move the clips closer together.", code="bad_skill")
    hits = sorted(round(tr.hit) for tr in tracks if tr.hit > 0)
    hit = spec["hit"] if spec["hit"] is not None else (hits[0] if hits else None)
    rng = np.random.default_rng(11)
    frames, durs = [], []
    for t in times:
        out = np.zeros((h, w, 4), np.uint8)
        for i in order:
            tr = tracks[i]
            lt = float(t - tr.c["start"])
            if not 0 <= lt < tr.length:
                continue
            ghosts = [(lt - g * 1.5 * step, 1 - g / (tr.c["trail"] + 1)) for g in range(tr.c["trail"], 0, -1)] if tr.c["trail"] else []
            for gt, op in [*ghosts, (lt, 1)]:
                if gt < 0:
                    continue
                a = tr.picture(gt if op == 1 else lt, targets)
                if op < 1:
                    a = thin(a, op * .7, not tr.clip.pixel)
                x, y = tr.place(gt)
                x, y = x - tr.clip.pivot[0] - x0, y - tr.clip.pivot[1] - y0
                ah, aw = a.shape[:2]
                sx, sy, ex, ey = max(0, -x), max(0, -y), min(aw, w - x), min(ah, h - y)
                if ex > sx and ey > sy:
                    out[y + sy:y + ey, x + sx:x + ex] = remix._over(out[y + sy:y + ey, x + sx:x + ex], a[sy:ey, sx:ex], tr.c["blend"])
        if spec["shake"] and hit is not None and 0 <= t - hit < 240:
            k = spec["shake"] * (1 - (t - hit) / 240)
            out = remix._shift(out, int(round(rng.uniform(-k, k))), int(round(rng.uniform(-k, k))))
        if frames and np.array_equal(frames[-1], out):
            durs[-1] += step
        else:
            frames.append(out)
            durs.append(step)
    while len(frames) > 1 and not (frames[-1][..., 3] > 0).any():       # an empty tail is of no use in a game
        frames.pop()
        durs.pop()
    clip = remix.Clip(frames, durs, (-x0, -y0), spec["loop"], all(tr.clip.pixel for tr in tracks), notes)
    at = np.cumsum([0, *durs])
    info = {"total": int(sum(durs)), "hit": hit, "hit_frame": None if hit is None else int(min(len(frames) - 1, np.searchsorted(at, hit, side="left"))),
            "tracks": [{"id": tr.c["id"], "start": tr.c["start"], "length": round(tr.length), "natural": round(tr.natural), "repeats": tr.repeat, "hit": round(tr.hit)} for tr in tracks],
            "step": step}
    return clip, info


# ---------------------------------------------------------------- recipes: two sources → a timeline
def _o(key, label, zh, default, lo, hi, step=1):
    return {"key": key, "label": label, "label_zh": zh, "type": "int", "default": default, "min": lo, "max": hi, "step": step}


GAP = _o("overlap", "Turns into B over (ms)", "变化过程（毫秒）", 260, 0, 1000, 20)
RECIPES = {
    "strike_spread": ("A strikes, B spreads", "A 劈下 → 变成 B 扩散", "A hits the ground, its colours turn into B, and B spreads from there.", "A 命中地面，颜色逐渐变成 B，B 从命中点向外扩散。",
                      [GAP, _o("strikes", "Strikes", "劈几次", 1, 1, 5), _o("shake", "Shake on hit (px)", "命中抖动（像素）", 1, 0, 6)]),
    "shot_burst": ("A flies, B bursts", "A 飞过去 → B 炸开", "A flies to the target and bursts into B on impact.", "A 飞向目标，命中时变成 B 炸开。",
                   [_o("distance", "Distance (px)", "飞行距离（像素）", 96, 16, 320, 8), _o("flight", "Flight time (ms)", "飞行时间（毫秒）", 420, 120, 2000, 20), GAP,
                    _o("shake", "Shake on hit (px)", "命中抖动（像素）", 1, 0, 6)]),
    "charge_release": ("A gathers, B is released", "A 蓄力 → 释放 B", "A gathers at one point, then turns into B.", "A 在原地蓄力，然后转为 B 释放。",
                       [_o("charge", "Gathering time (ms)", "蓄力时间（毫秒）", 700, 200, 3000, 50), GAP]),
    "fusion": ("A and B together", "A + B 融合", "Both play in the same place at once, blended.", "两种效果在同一位置同时播放并叠加。",
               [_o("time", "Lasts (ms)", "持续时间（毫秒）", 1200, 300, 6000, 50), _o("back", "Size of B (%)", "B 的大小（%）", 100, 25, 300, 5)]),
    "trail": ("A flies and leaves B behind", "A 飞过 → 沿途留下 B", "A flies past; copies of B appear along its path.", "A 飞过，沿途依次留下 B。",
              [_o("distance", "Distance (px)", "飞行距离（像素）", 128, 32, 320, 8), _o("flight", "Flight time (ms)", "飞行时间（毫秒）", 600, 200, 3000, 20), _o("count", "Copies of B", "B 的数量", 3, 1, 6),
               _o("size", "Size of B (%)", "B 的大小（%）", 75, 25, 200, 5)]),
    "rain": ("A rains down, then B", "A 连续落下 → 最后 B", "A comes down several times around the target, B finishes it.", "A 在目标周围多次落下，最后由 B 收尾。",
             [_o("count", "Times", "次数", 4, 2, 8), _o("area", "Area (px)", "范围（像素）", 36, 0, 160, 2), _o("every", "Every (ms)", "间隔（毫秒）", 150, 40, 800, 10), _o("shake", "Shake on hit (px)", "命中抖动（像素）", 1, 0, 6)]),
}


def _fly(kind):
    """A bolt or a slash flies as it is; things on the ground are carried small."""
    return 1.0 if kind in ("projectile", "swing", None) else .6


def compose(recipe: str, a: dict, b: dict, options: dict | None = None, look_a=None, look_b=None) -> dict:
    """Timeline for `recipe` with sources a and b ({"builder","params"} or {"asset"})."""
    if recipe not in RECIPES:
        raise StudioError(f"Unknown recipe {recipe}; see skill_recipes", code="bad_skill")
    spec_opts = RECIPES[recipe][4]
    given = dict(options or {})
    bad = set(given) - {x["key"] for x in spec_opts}
    if bad:
        raise StudioError(f"Unknown option {sorted(bad)} for {recipe}; known: {[x['key'] for x in spec_opts]}", code="bad_skill")
    o = {x["key"]: _num(x["key"], given.get(x["key"], x["default"]), "int", x["min"], x["max"]) for x in spec_opts}
    ma, mb = META.get(a.get("builder"), (None, None, None)), META.get(b.get("builder"), (None, None, None))
    hit_a, kind_a, kind_b = ma[1] or 160, ma[2], mb[2]
    A = {"source": a, "label": "A", **({"look": look_a} if look_a else {})}
    B = {"source": b, "label": "B", **({"look": look_b} if look_b else {})}
    ground_b = kind_b in ("ground", "cloud", "around", None)
    clips: list[dict] = []
    shake = o.get("shake", 0)
    if recipe == "strike_spread":
        n = o["strikes"]
        for i in range(n):
            last = i == n - 1
            clips.append({**A, "id": f"a{i + 1}", "start": i * 230, "layer": 1, "x": 0 if last else (-1) ** i * 12, "y": 0 if last else (i % 3 - 1) * 5,
                          **({"become": "b", "become_ms": o["overlap"] + 60, "length": hit_a + o["overlap"] + 100, "fade_out": 100} if last and o["overlap"] else {})})
        t = (n - 1) * 230 + hit_a
        clips.append({**B, "id": "b", "start": t, "grow": o["overlap"] if ground_b else 0, "layer": 0})
        hit = t
    elif recipe == "shot_burst":
        k = _fly(kind_a)
        clips.append({**A, "id": "a", "start": 0, "length": o["flight"], "repeat": True, "x": -o["distance"], "y": 0, "to_x": 0, "to_y": 0, "ease": "in", "scale": k, "layer": 1, "trail": 2,
                      **({"become": "b", "become_ms": min(o["overlap"], o["flight"])} if o["overlap"] else {})})
        clips.append({**B, "id": "b", "start": max(0, o["flight"] - 40), "layer": 0, "grow": min(160, o["overlap"]) if ground_b else 0})
        hit = o["flight"]
    elif recipe == "charge_release":
        clips.append({**A, "id": "a", "start": 0, "length": o["charge"], "repeat": True, "fade_in": min(240, o["charge"] // 3), "layer": 1,
                      **({"become": "b", "become_ms": min(o["overlap"], o["charge"])} if o["overlap"] else {}), "fade_out": min(120, o["overlap"])})
        clips.append({**B, "id": "b", "start": max(0, o["charge"] - 60), "layer": 0, "grow": min(200, o["overlap"]) if ground_b else 0})
        hit = o["charge"]
    elif recipe == "fusion":
        t = o["time"]
        clips.append({**B, "id": "b", "start": 0, "length": t, "repeat": True, "scale": o["back"] / 100, "fade_in": 160, "fade_out": 200, "layer": 0})
        clips.append({**A, "id": "a", "start": 0, "length": t, "repeat": True, "fade_in": 160, "fade_out": 200, "layer": 1, "blend": "screen"})
        hit = None
    elif recipe == "trail":
        n, d, f = o["count"], o["distance"], o["flight"]
        for i in range(n):
            p = (i + 1) / (n + 1)
            clips.append({**B, "id": f"b{i + 1}", "start": int(f * p), "x": int(-d / 2 + d * p), "y": 0, "scale": o["size"] / 100, "layer": 0, "grow": 140 if ground_b else 0, "fade_out": 160})
        clips.append({**A, "id": "a", "start": 0, "length": f, "repeat": True, "x": -d // 2, "to_x": d // 2, "scale": _fly(kind_a), "layer": 1, "trail": 2, "fade_out": 100})
        hit = None
    else:
        n, r = o["count"], o["area"]
        for i in range(n):          # evenly spread angles, so drops do not land on each other
            ang = i * 2.399963
            q = r * math.sqrt((i + .5) / n)
            clips.append({**A, "id": f"a{i + 1}", "start": i * o["every"], "x": int(q * math.cos(ang)), "y": int(q * math.sin(ang) * .55), "layer": 1})
        hit = (n - 1) * o["every"] + hit_a
        clips.append({**B, "id": "b", "start": hit, "layer": 0, "grow": 200 if ground_b else 0})
    # an endless source at the end (whirlpool, cloud) gets a fitting length and an exit
    for c in clips:
        if c["label"] == "B" and not c.get("length") and kind_b in ("ground", "cloud", "around") and mb[1] == 0:
            c.update(length=1100, repeat=True, fade_out=240)
    return normalize({"clips": clips, "shake": shake, "hit": hit, "recipe": {"id": recipe, "a": a, "b": b, "options": o, **({"look_a": look_a} if look_a else {}), **({"look_b": look_b} if look_b else {})}})


def _b(builder, **params):
    return {"builder": builder, "params": params}


COMBOS = [
    {"id": "thunder_lava", "name": "Thunder Magma", "name_zh": "雷霆熔岩", "recipe": "strike_spread", "a": _b("lightning_strike", thickness=2), "b": _b("lava_burn"), "options": {}},
    {"id": "fire_ice", "name": "Frostfire Bolt", "name_zh": "霜火弹", "recipe": "shot_burst", "a": _b("fireball"), "b": _b("ice_field"), "options": {}},
    {"id": "holy_thunder", "name": "Judgment Storm", "name_zh": "天罚雷暴", "recipe": "rain", "a": _b("lightning_strike", color="yellow"), "b": _b("holy_judgment"), "options": {"count": 4}},
    {"id": "toxic_gale", "name": "Toxic Tornado", "name_zh": "剧毒龙卷", "recipe": "fusion", "a": _b("gale"), "b": _b("poison_cloud"), "options": {}},
    {"id": "abyss_meteor", "name": "Abyss Meteor", "name_zh": "深渊陨星", "recipe": "strike_spread", "a": _b("meteor"), "b": _b("dark_vortex"), "options": {"overlap": 300}},
    {"id": "steam", "name": "Steam Eruption", "name_zh": "蒸汽喷发", "recipe": "charge_release", "a": _b("whirlpool"), "b": _b("fire_pillar"), "options": {}},
    {"id": "frost_trail", "name": "Frost Dash", "name_zh": "寒霜疾行", "recipe": "trail", "a": _b("sword_slash"), "b": _b("frost_nova"), "options": {}},
    {"id": "earth_thunder", "name": "Thunder Quake", "name_zh": "雷震地裂", "recipe": "strike_spread", "a": _b("lightning_strike", color="purple"), "b": _b("earth_spike"), "options": {"strikes": 2, "overlap": 160}},
]


def describe() -> dict:
    return {"recipes": [{"id": k, "name": v[0], "name_zh": v[1], "text": v[2], "text_zh": v[3], "options": v[4]} for k, v in RECIPES.items()],
            "combos": COMBOS, "sources": [{"builder": k, "kind": m[2], "hit_ms": m[1]} for k, m in META.items()],
            "clip_fields": {**{k: {"type": v[0].rstrip("?"), "default": v[1], "min": v[2], "max": v[3]} for k, v in FIELDS.items()}, **{k: {"choices": list(v)} for k, v in CHOICES.items()}},
            "limits": {"clips": MAX_CLIPS, "frames": MAX_FRAMES, "side": MAX_SIDE, "ms": MAX_MS}}


class SkillMixin:
    """Mixed into Studio."""
    _skill_cache: OrderedDict = OrderedDict()

    def _skill_source(self, pid: str, c: dict):
        src = c["source"]
        if src.get("asset"):
            clip = self.remix_clip(pid, src["asset"])
            ev = (self.ws.get_asset(pid, src["asset"])["animation"].get("events") or [])
            i = next((e["frame"] for e in ev if e.get("type") == "hit"), None)
            hit = None if i is None else sum(clip.durations[:i])
        else:
            key = json.dumps([str(self.ws.root), src], sort_keys=True)
            hitm = META.get(src["builder"], (None, None, None))
            if key not in self._skill_cache:
                r = self.forge_preview(src["builder"], src.get("params"), src.get("edits"))
                import base64
                import io

                from PIL import Image

                from .procedural import BUILDERS
                b = BUILDERS[src["builder"]]
                ims = [Image.open(io.BytesIO(base64.b64decode(u.split(",", 1)[1]))) for u in r["frames"]]
                w, h = ims[0].size
                piv = (int(w * hitm[0][0]), int(h * hitm[0][1])) if hitm[0] else tuple(b.pivot(**(src.get("params") or {}))) if hasattr(b, "pivot") else (w // 2, h // 2)
                self._skill_cache[key] = remix.from_images(ims, r["durations"], piv, r["loop"], True)
                while len(self._skill_cache) > 48:
                    self._skill_cache.popitem(last=False)
            clip, hit = copy.deepcopy(self._skill_cache[key]), hitm[1]
        chain = []
        if c["look"]:
            chain = c["look"] if isinstance(c["look"], list) else next((p["chain"] for p in self.remix_presets() if p["id"] == c["look"]), None)
            if chain is None:
                raise StudioError(f"Unknown look {c['look']}; see remix_ops", code="bad_skill")
        for op, val in (("scale", c["scale"] != 1 and {"factor": c["scale"]}), ("flip", c["flip"] and {"horizontal": True, "vertical": False}), ("rotate", c["rotate"] % 360 and {"degrees": c["rotate"] % 360})):
            if val:
                chain = [*chain, {"op": op, **val}]
        if chain:
            ctx = remix.Context(lambda x: self.remix_clip(pid, x))
            for st in remix.normalize_chain([x for x in chain if x["op"] not in ("scale", "rotate")]) + [x for x in chain if x["op"] in ("scale", "rotate")]:
                clip = remix.OPS[st["op"]].fn(clip, st, ctx)
        return clip, hit

    def skill_render(self, pid: str, spec: dict):
        spec = normalize(spec)
        clip, info = render(spec, lambda c: self._skill_source(pid, c))
        return spec, clip, info

    def skill_preview(self, pid: str, spec: dict) -> dict:
        from .remix_service import png_url
        spec, clip, info = self.skill_render(pid, spec)
        return {"spec": spec, "frames": [png_url(im) for im in remix.to_images(clip)], "durations": clip.durations, "size": list(clip.size), "pivot": list(clip.pivot),
                "loop": clip.loop, "notes": clip.notes, **info}

    def skill_save(self, pid: str, spec: dict, name: str | None = None, replace: str | None = None, tags: list | None = None) -> dict:
        """Save as a new effect asset, or (replace = asset id) change that skill in place and keep the old state as a version."""
        old = self.ws.get_asset(pid, replace) if replace else None
        if old:
            self.ws.require_owned(old)
            if not old.get("skill"):
                raise StudioError("This asset was not made in the skill composer", code="bad_skill")
        spec, clip, info = self.skill_render(pid, spec)
        used = list(dict.fromkeys(c["source"]["asset"] for c in spec["clips"] if c["source"].get("asset")))
        fixture = any((self.ws.get_asset(pid, x).get("provider") or {}).get("is_test_fixture") for x in used)
        w, h = clip.size
        piv = [int(v) for v in clip.pivot]
        partial = any(((f[..., 3] > 0) & (f[..., 3] < 255)).any() for f in clip.frames)
        builders = [c["source"]["builder"] for c in spec["clips"] if c["source"].get("builder")]
        auto = ["skill", "combo"] + sorted({t for b in builders for t in b.split("_")})
        new = create_animation_asset(
            self.ws, pid, str(name or (old or {}).get("name") or "New skill").strip()[:120], list(zip(remix.to_images(clip), clip.durations)), anim_name="skill",
            mode="pixel" if clip.pixel else "hd", params={"mode": "pixel" if clip.pixel else "hd", "anchor": "source", "padding": 0, "canvas": [w, h], "pivot": piv, "source_pivot": piv,
                                                          **({"binary_alpha": False} if clip.pixel and partial else {})},
            provider={"id": "skill", "kind": "derived", "is_test_fixture": fixture}, origin="fixture" if fixture else "procedural", asset_type="effect", loop=clip.loop,
            events=[{"frame": info["hit_frame"], "type": "hit"}] if info["hit_frame"] is not None else [], tags=[*auto, *(tags or []), *(["test-fixture"] if fixture else [])])
        new["skill"] = spec
        if used:
            new["derived_from"] = {"asset_id": used[0], "at": now(), "others": used[1:]}
        self.ws.save_asset(new)
        check_asset(self.ws, new)
        if old:
            out = self._adopt_redo(old, self.ws.get_asset(pid, new["id"]), {"builder": None, "params": {}, "edits": {}}, {"skill": spec}, name, "skill changed")
            shutil.rmtree(self.ws.asset_dir(pid, new["id"]), ignore_errors=True)
            return out
        return self.ws.get_asset(pid, new["id"])
