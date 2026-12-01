"""``tiled_tmx``: top-down tile packs — whole tilesets, animated props cut at fixed cells, Tiled ``.tmx`` scenes
rendered with their tile animations (Craftpix pixel dungeon shape). config:

  tile, base_tags, fingerprint (file that must exist), tilesets [{key, name, tags}] (``PNG/<key>.png``),
  props [{id, name, sheet, x, y, w, h, frames, dx, dy, ms, loop, hold_last, ping_pong, tags}] (frames step by dx, dy),
  scenes [{id, name, file, tags}].
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from functools import reduce
from pathlib import Path

from PIL import Image

NAME = "tiled_tmx"


def available(root: Path, config: dict) -> bool:
    return (root / config.get("fingerprint", "PNG")).exists()


def items(root: Path, options: dict, config: dict) -> list[dict]:
    base = list(config.get("base_tags", []))
    out = []
    for t in config.get("tilesets", []):
        f = root / "PNG" / f"{t['key']}.png"
        if f.is_file():
            out.append({"id": f"tileset/{t['key'].lower()}", "name": t["name"], "type": "tileset", "group": "Scenery",
                        "tags": base + ["scenery", "environment"] + t["tags"], "frames": 1, "file": f"PNG/{t['key']}.png"})
    for p in config.get("props", []):
        if (root / "PNG" / f"{p['sheet']}.png").is_file():
            out.append({"id": f"prop/{p['id']}", "name": p["name"], "type": "environment", "group": "Scenery",
                        "tags": base + ["scenery", "prop", "animated"] + (["loop"] if p["loop"] else []) + p["tags"],
                        "frames": p["frames"], "file": f"PNG/{p['sheet']}.png"})
    for s in config.get("scenes", []):
        if (root / s["file"]).is_file():
            out.append({"id": f"scene/{s['id']}", "name": s["name"], "type": "environment", "group": "Scenery",
                        "tags": base + s["tags"], "frames": None, "file": s["file"]})
    return out


def load(item: dict, root: Path, options: dict, config: dict) -> dict:
    tile = int(config.get("tile", 16))
    kind, key = item["id"].split("/", 1)
    if kind == "tileset":
        src = root / item["file"]
        with Image.open(src) as im:
            sheet = im.convert("RGBA")
        w, h = sheet.size
        return {"frames": [(sheet, 100)], "canvas": [w, h], "pivot": [0, 0], "loop": False, "source_file": src, "full_bleed": True,
                "extra": {"tileset": {"tile_width": tile, "tile_height": tile, "columns": w // tile, "rows": h // tile,
                                      "source": item["file"]}}}
    if kind == "prop":
        p = next(x for x in config["props"] if x["id"] == key)
        with Image.open(root / "PNG" / f"{p['sheet']}.png") as im:
            sheet = im.convert("RGBA")
        w, h = p["w"], p["h"]
        rects = [[p["x"] + i * p["dx"], p["y"] + i * p["dy"], w, h] for i in range(p["frames"])]
        frames = [(sheet.crop((r[0], r[1], r[0] + w, r[1] + h)), p["ms"]) for r in rects]
        return {"frames": frames, "canvas": [w, h], "pivot": [w // 2, h - 1], "loop": p["loop"], "hold_last": p["hold_last"],
                "ping_pong": p["ping_pong"], "source_file": root / item["file"], "source_rects": rects}
    if kind == "scene":
        frames, ms = render_tmx(root / item["file"])
        w, h = frames[0].size
        return {"frames": [(f, ms) for f in frames], "canvas": [w, h], "pivot": [0, 0], "loop": True, "full_bleed": True,
                "source_file": root / item["file"]}
    raise ValueError(item["id"])


# ---------------------------------------------------------------- Tiled map renderer (orthogonal, CSV, infinite chunks)
FLIP_H, FLIP_V, FLIP_D = 0x80000000, 0x40000000, 0x20000000


def render_tmx(path: Path, max_frames: int = 48) -> tuple[list[Image.Image], int]:
    """Render every visible tile layer of a Tiled map, animating animated tiles. Returns (frames, frame_ms)."""
    root = ET.parse(path).getroot()
    tw, th = int(root.get("tilewidth")), int(root.get("tileheight"))
    sets = []
    for ts in root.findall("tileset"):
        img = ts.find("image")
        with Image.open(path.parent / img.get("source")) as im:
            sheet = im.convert("RGBA")
        anims = {int(t.get("id")): [(int(f.get("tileid")), int(f.get("duration"))) for f in t.find("animation")]
                 for t in ts.findall("tile") if t.find("animation") is not None}
        sets.append({"first": int(ts.get("firstgid")), "cols": int(ts.get("columns")), "sheet": sheet, "anims": anims, "cache": {}})
    sets.sort(key=lambda s: s["first"])
    layers = []
    for lay in root.findall("layer"):
        if lay.get("visible") == "0":
            continue
        cells = {}
        data = lay.find("data")
        for ch in (data.findall("chunk") or [data]):
            cx, cy, cw = int(ch.get("x", 0)), int(ch.get("y", 0)), int(ch.get("width", lay.get("width")))
            vals = [int(v) for v in ch.text.replace("\n", "").split(",") if v.strip()]
            for i, g in enumerate(vals):
                if g:
                    cells[(cx + i % cw, cy + i // cw)] = g
        layers.append((float(lay.get("opacity", 1)), cells))
    pts = [p for _, c in layers for p in c]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    x1, y1 = max(p[0] for p in pts) + 1, max(p[1] for p in pts) + 1
    durs = [d for s in sets for a in s["anims"].values() for _, d in a]
    totals = [sum(d for _, d in a) for s in sets for a in s["anims"].values()]
    step = reduce(math.gcd, durs) if durs else 100
    period = reduce(lambda a, b: a * b // math.gcd(a, b), totals, step) if totals else step
    n = max(1, min(max_frames, period // step))

    def tile(gid: int, t: int) -> Image.Image | None:
        flags, g = gid & 0xE0000000, gid & 0x1FFFFFFF
        s = next((s for s in reversed(sets) if g >= s["first"]), None)
        if s is None:
            return None
        lid = g - s["first"]
        if lid in s["anims"]:
            seq = s["anims"][lid]
            tt = t % sum(d for _, d in seq)
            for tid, d in seq:
                if tt < d:
                    lid = tid
                    break
                tt -= d
        key = (lid, flags)
        if key not in s["cache"]:
            c, r = lid % s["cols"], lid // s["cols"]
            im = s["sheet"].crop((c * tw, r * th, (c + 1) * tw, (r + 1) * th))
            if flags & FLIP_D:
                im = im.transpose(Image.Transpose.TRANSPOSE)
            if flags & FLIP_H:
                im = im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            if flags & FLIP_V:
                im = im.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            s["cache"][key] = im
        return s["cache"][key]

    frames = []
    for k in range(n):
        canvas = Image.new("RGBA", ((x1 - x0) * tw, (y1 - y0) * th), (0, 0, 0, 0))
        for opacity, cells in layers:
            lay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            for (x, y), g in cells.items():
                im = tile(g, k * step)
                if im is not None:
                    lay.alpha_composite(im, ((x - x0) * tw, (y - y0) * th))
            if opacity < 1:
                a = lay.getchannel("A").point(lambda v: round(v * opacity))
                lay.putalpha(a)
            canvas.alpha_composite(lay)
        frames.append(canvas)
    return frames, step
