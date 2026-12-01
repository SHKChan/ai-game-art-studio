# -*- coding: utf-8 -*-
"""Slice a 4-view A-Pose turnaround sheet into connected components (Front/Left/Back/Right),
scale all views to an identical vertical height and floor baseline, and prepare standalone weapon input."""

import argparse
import os
import numpy as np
from PIL import Image
from scipy import ndimage

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_3D_DIR = os.path.dirname(SCRIPTS_DIR)
DEFAULT_ASSET_DIR = os.path.join(REPO_3D_DIR, "assets", "chibi-mage")
SLOT_NAMES = ["front", "left", "back", "right"]


def prepare_inputs(
    src_4view: str,
    src_staff: str,
    out_dir: str,
    comfy_input: str | None = None,  # studio: uploads go through the ComfyUI API
    prefix: str = "mage_mv",
    flip_left: bool = False,
    target_h: int = 870,
    base_y_bottom: int = 950,
    slot_order: list[str] | None = None,
):
    os.makedirs(out_dir, exist_ok=True)
    if comfy_input:
        os.makedirs(comfy_input, exist_ok=True)

    img = Image.open(src_4view).convert("RGB")
    arr = np.array(img)
    fg = arr.min(axis=2) < 238
    labeled, _ = ndimage.label(fg, structure=np.ones((3, 3), dtype=int))
    counts = np.bincount(labeled.ravel())
    comp_ids = np.argsort(counts[1:])[::-1][:4] + 1

    comps = []
    for cid in comp_ids:
        ys, xs = np.where(labeled == cid)
        comps.append((float(xs.mean()), int(cid), int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())))
    comps.sort(key=lambda t: t[0])

    ref_h = max(c[5] - c[4] + 1 for c in comps)
    tiles = []
    for name, (_, cid, x0, x1, y0, y1) in zip(slot_order or SLOT_NAMES, comps):
        comp_mask = labeled == cid
        halo = ndimage.binary_dilation(comp_mask, iterations=1) & ((labeled == 0) | comp_mask)
        cut_arr = np.full_like(arr, 255)
        cut_arr[halo] = arr[halo]

        pad = 4
        cx0, cx1 = max(0, x0 - pad), min(arr.shape[1] - 1, x1 + pad)
        cy0, cy1 = max(0, y0 - pad), min(arr.shape[0] - 1, y1 + pad)
        crop = Image.fromarray(cut_arr[cy0:cy1 + 1, cx0:cx1 + 1])

        if flip_left and name == "left":
            crop = crop.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

        scale = target_h / float(ref_h)
        nw = max(1, int(round(crop.width * scale)))
        nh = max(1, int(round(crop.height * scale)))
        resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)

        canvas = Image.new("RGB", (1024, 1024), (255, 255, 255))
        px = (1024 - nw) // 2
        py = max(0, base_y_bottom - nh)
        canvas.paste(resized, (px, py))

        fn = f"{prefix}_{name}.png"
        canvas.save(os.path.join(out_dir, fn))
        if comfy_input:
            canvas.save(os.path.join(comfy_input, fn))
        tiles.append(canvas)
        print(f"SLICE {name}: bbox=({x0},{y0})-({x1},{y1}) -> {nw}x{nh}", flush=True)

    strip = Image.new("RGB", (1024 * 4, 1024), (240, 240, 240))
    by_name = dict(zip(slot_order or SLOT_NAMES, tiles))
    tiles = [by_name[n] for n in SLOT_NAMES]
    for i, t in enumerate(tiles):
        strip.paste(t, (i * 1024, 0))
    strip.resize((2048, 512), Image.Resampling.LANCZOS).save(os.path.join(out_dir, "sliced_4views_check.png"))

    if src_staff and os.path.exists(src_staff):
        st_img = Image.open(src_staff).convert("RGB")
        st_arr = np.array(st_img)
        st_fg = st_arr.min(axis=2) < 238
        sys_s, sxs_s = np.where(st_fg)
        scrop = st_img.crop((
            max(0, int(sxs_s.min()) - 10),
            max(0, int(sys_s.min()) - 10),
            min(st_img.width, int(sxs_s.max()) + 11),
            min(st_img.height, int(sys_s.max()) + 11),
        ))
        side = int(max(scrop.size) * 1.14)
        st_sq = Image.new("RGB", (side, side), (255, 255, 255))
        st_sq.paste(scrop, ((side - scrop.width) // 2, (side - scrop.height) // 2))
        st_out = st_sq.resize((1024, 1024), Image.Resampling.LANCZOS)
        staff_fn = f"{prefix}_staff.png"
        st_out.save(os.path.join(out_dir, staff_fn))
        if comfy_input:
            st_out.save(os.path.join(comfy_input, staff_fn))
        print(f"STAFF_PREPARED: {staff_fn}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src-4view", default=os.path.join(DEFAULT_ASSET_DIR, "concept", "turnaround_4view_clean.jpg"))
    p.add_argument("--src-staff", default=os.path.join(DEFAULT_ASSET_DIR, "concept", "staff_standalone_clean.jpg"))
    p.add_argument("--out-dir", default=os.path.join(DEFAULT_ASSET_DIR, "inputs"))
    p.add_argument("--comfy-input", default="", help="optional copy target (studio leaves it empty)")
    p.add_argument("--prefix", default="mage_mv")
    p.add_argument("--flip-left", action="store_true", help="Horizontally flip Panel 2 so profile faces LEFT (az=90)")
    p.add_argument("--slot-order", default="front,left,back,right",
                   help="Slot name of each panel left-to-right, e.g. front,right,back,left when panel 2 faces right")
    args = p.parse_args()
    order = [s.strip() for s in args.slot_order.split(",")]
    if sorted(order) != sorted(SLOT_NAMES):
        raise SystemExit(f"--slot-order must be a permutation of {SLOT_NAMES}")
    prepare_inputs(args.src_4view, args.src_staff, args.out_dir, args.comfy_input, args.prefix, args.flip_left,
                   slot_order=order)


if __name__ == "__main__":
    main()
