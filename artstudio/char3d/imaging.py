"""G1 auto-checks on the slices written by ``prepare_multiview_inputs.py`` (white 1024x1024 canvases).

The slicer itself is the owner's script; these checks only read its output so the reviewer (and an agent)
sees the SOP's G1 list as data: four views, equal height, shared floor line, no neighbour fragments,
no black 2D outline.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from ..processing.sheet import label

WHITE_T = 238  # same foreground threshold as prepare_multiview_inputs.py


def _fg(im: Image.Image) -> np.ndarray:
    a = np.asarray(im.convert("RGB"))
    return a.min(axis=2) < WHITE_T


def fourview_checks(tiles: dict[str, Image.Image]) -> dict:
    boxes, frags, dark = {}, {}, {}
    for name, im in tiles.items():
        fg = _fg(im)
        if not fg.any():
            boxes[name] = None
            continue
        ys, xs = np.nonzero(fg)
        boxes[name] = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        lab, n = label(fg)
        sizes = np.bincount(lab.ravel())[1:] if n else np.array([])
        big = sizes.max() if len(sizes) else 0
        frags[name] = int(((sizes > 50) & (sizes < big * 0.02)).sum()) if big else 0
        edge = fg & ~(np.roll(fg, 1, 0) & np.roll(fg, -1, 0) & np.roll(fg, 1, 1) & np.roll(fg, -1, 1))
        rgb = np.asarray(im.convert("RGB"))[edge].astype(np.int32)
        dark[name] = round(float((rgb.sum(-1) / 3 < 40).mean()), 3) if len(rgb) else 0.0
    present = {k: v for k, v in boxes.items() if v}
    heights = {k: v[3] - v[1] for k, v in present.items()}
    bottoms = {k: v[3] for k, v in present.items()}
    hmax = max(heights.values()) if heights else 0
    return {
        "views": {"ok": len(present) == 4, "value": sorted(present)},
        "equal_height": {"ok": bool(heights) and (hmax - min(heights.values())) <= max(4, 0.03 * hmax), "value": heights},
        "baseline": {"ok": bool(bottoms) and (max(bottoms.values()) - min(bottoms.values())) <= 6, "value": bottoms},
        "no_fragments": {"ok": not any(frags.values()), "value": frags},
        "no_black_outline": {"ok": max(dark.values(), default=0) < 0.35, "value": dark},
    }


def upscale(im: Image.Image, k: int) -> Image.Image:
    return im.resize((im.width * k, im.height * k), Image.NEAREST) if k > 1 else im
