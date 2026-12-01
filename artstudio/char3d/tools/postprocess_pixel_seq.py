# -*- coding: utf-8 -*-
"""V2 Post-processor turning 512x512 4-pass renders (Cel + Depth + Normal + FlatAlbedo) into:
  1. Razor-sharp 512x512 2D Hand-Inked HD Sprite Sequence (idle_seq_hd/ + idle_hd.gif)
  2. Crisp 128x128 True RPG Pixel-Art Sequence with locked concept palette & 1px multi-cue ink
     (idle_seq_pixel/ + idle_pixel_x4.gif)
  3. Native-resolution side-by-side comparison sheets (idle_style_compare.png, idle_8frame_compare.png)
"""

import argparse
import json
import os
import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage


def _rgb_to_hsv_np(rgb01: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb01[..., 0], rgb01[..., 1], rgb01[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    df = mx - mn
    h = np.zeros_like(mx)
    nz = df > 1e-6
    rm, gm, bm = nz & (mx == r), nz & (mx == g), nz & (mx == b)
    h[rm] = ((g[rm] - b[rm]) / df[rm]) % 6.0
    h[gm] = ((b[gm] - r[gm]) / df[gm]) + 2.0
    h[bm] = ((r[bm] - g[bm]) / df[bm]) + 4.0
    h = (h / 6.0) % 1.0
    s = np.divide(df, mx, out=np.zeros_like(mx), where=mx > 1e-6)
    return h, s, mx


def _hsv_to_rgb_np(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    h6 = (h % 1.0) * 6.0
    i = np.floor(h6).astype(np.int32) % 6
    f = h6 - np.floor(h6)
    p, q, t = v * (1.0 - s), v * (1.0 - f * s), v * (1.0 - (1.0 - f) * s)
    out = np.empty(h.shape + (3,), dtype=np.float32)
    for k, vals in enumerate(((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))):
        m = i == k
        out[m] = np.stack([vals[0][m], vals[1][m], vals[2][m]], -1)
    return np.clip(out, 0.0, 1.0)


def _kmeans_colors(pts: np.ndarray, k: int, iters: int = 12) -> np.ndarray:
    if len(pts) == 0:
        return np.zeros((0, 3), dtype=np.uint8)
    if len(pts) <= k:
        return np.unique(np.round(pts).astype(np.uint8), axis=0)
    lum = pts.mean(axis=1)
    idx = np.linspace(0, len(pts) - 1, k).astype(int)
    centers = pts[np.argsort(lum)[idx]].astype(np.float32).copy()
    for _ in range(iters):
        d2 = ((pts[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        labels = np.argmin(d2, axis=1)
        new_c = centers.copy()
        for ci in range(k):
            m = labels == ci
            if np.any(m):
                new_c[ci] = pts[m].mean(axis=0)
        if np.allclose(new_c, centers, atol=0.3):
            centers = new_c
            break
        centers = new_c
    return np.clip(np.round(centers), 0, 255).astype(np.uint8)


def extract_concept_palette(concept_path: str, profile: str = "witch") -> np.ndarray:
    """Extract a balanced ~42-44 color concept-anchored palette across all material families."""
    im = Image.open(concept_path).convert("RGBA")
    arr = np.array(im, dtype=np.uint8)
    rgb01 = arr[:, :, :3].astype(np.float32) / 255.0

    fg = (arr[:, :, 3] > 200) & ~((arr[:, :, 0] > 240) & (arr[:, :, 1] > 240) & (arr[:, :, 2] > 240))
    gray = rgb01.mean(axis=2)
    loc_mean = ndimage.uniform_filter(gray, size=3)
    loc_sq = ndimage.uniform_filter(gray * gray, size=3)
    loc_std = np.sqrt(np.maximum(0.0, loc_sq - loc_mean * loc_mean))
    clean = fg & (loc_std < 0.085) & (gray > 0.08)

    pts = arr[clean][:, :3].astype(np.float32)
    h, s, v = _rgb_to_hsv_np(pts / 255.0)

    if profile == "archer":
        buckets = [
            ("blonde_hair_gold", (h >= 0.08) & (h <= 0.165) & (s >= 0.35) & (v >= 0.45), 7),
            ("forest_green", (h >= 0.21) & (h <= 0.44) & (s >= 0.22) & (v >= 0.16), 7),
            ("brown_leather_bow", (h >= 0.035) & (h <= 0.12) & (s >= 0.28) & (v >= 0.16) & (v <= 0.62), 6),
            ("silver_steel", (s <= 0.22) & (v >= 0.42), 5),
            ("cream_fur", (s <= 0.20) & (v >= 0.72), 4),
            ("emerald_eyes", (h >= 0.22) & (h <= 0.42) & (s >= 0.42) & (v >= 0.22) & (v <= 0.68), 3),
            ("skin", (h >= 0.025) & (h <= 0.09) & (s >= 0.18) & (s <= 0.50) & (v >= 0.58), 3),
        ]
        cols = []
        for _, mask, k in buckets:
            sub = pts[mask]
            if len(sub) >= k:
                cols.append(_kmeans_colors(sub, k))
        anchors = np.array([
            [22, 18, 28],     # deep charcoal-plum outline ink
            [32, 64, 34],     # deep forest green shadow
            [62, 112, 52],    # mid forest green
            [102, 152, 72],   # bright moss green highlight
            [68, 148, 56],    # emerald eye iris
            [248, 246, 240],  # warm cream / eye catchlight
            [205, 214, 226],  # light silver-steel pauldron
            [138, 148, 166],  # mid steel shadow
            [252, 222, 98],   # bright golden-blonde highlight
        ], dtype=np.uint8)
        cols.append(anchors)
        return np.unique(np.vstack(cols), axis=0)

    if profile == "knight":
        buckets = [
            ("blonde_hair_gold", (h >= 0.085) & (h <= 0.165) & (s >= 0.35) & (v >= 0.45), 7),
            ("silver_steel", (s <= 0.22) & (v >= 0.35), 7),
            ("dark_navy_armor", (h >= 0.52) & (h <= 0.74) & (s >= 0.15) & (v <= 0.45), 5),
            ("crimson_cape", ((h >= 0.90) | (h <= 0.04)) & (s >= 0.42) & (v >= 0.28), 5),
            ("brown_leather", (h >= 0.04) & (h <= 0.12) & (s >= 0.30) & (v >= 0.20) & (v <= 0.58), 3),
            ("sapphire_eyes", (h >= 0.54) & (h <= 0.68) & (s >= 0.40) & (v >= 0.32), 3),
            ("skin", (h >= 0.025) & (h <= 0.09) & (s >= 0.20) & (s <= 0.52) & (v >= 0.58), 3),
        ]
        cols = []
        for _, mask, k in buckets:
            sub = pts[mask]
            if len(sub) >= k:
                cols.append(_kmeans_colors(sub, k))
        anchors = np.array([
            [24, 20, 34],     # deep cool charcoal-navy outline ink
            [28, 36, 62],     # deep navy shadow / pupil
            [46, 115, 209],   # sapphire blue eye
            [248, 250, 255],  # crisp steel / eye catchlight
            [216, 224, 236],  # light silver-steel
            [156, 166, 184],  # mid silver-steel
            [96, 106, 126],   # shadow steel / fuller
            [255, 228, 108],  # bright golden-blonde highlight
        ], dtype=np.uint8)
        cols.append(anchors)
        return np.unique(np.vstack(cols), axis=0)

    buckets = [
        ("purple_robe", (h >= 0.67) & (h <= 0.80) & (s >= 0.35) & (v <= 0.82), 5),
        ("lavender_hair", (h >= 0.68) & (h <= 0.84) & (s >= 0.22) & (v > 0.58), 4),
        ("gold", (h >= 0.07) & (h <= 0.17) & (s >= 0.42) & (v >= 0.42), 5),
        ("wood", (h >= 0.03) & (h <= 0.12) & (s >= 0.25) & (v >= 0.22) & (v <= 0.62), 3),
        ("white_cream", (s <= 0.16) & (v >= 0.72), 4),
        ("lilac_grey_brim", (h >= 0.62) & (h <= 0.82) & (s >= 0.06) & (s <= 0.32) & (v >= 0.42) & (v <= 0.82), 3),
        ("crimson_sash", ((h >= 0.84) | (h <= 0.03)) & (s >= 0.42) & (v >= 0.35), 3),
        ("sapphire_cyan", (h >= 0.50) & (h <= 0.67) & (s >= 0.35), 4),
        ("skin", (h >= 0.03) & (h <= 0.085) & (s >= 0.20) & (s <= 0.46) & (v >= 0.65), 2),
    ]

    cols = []
    for _, mask, k in buckets:
        sub = pts[mask]
        if len(sub) >= k:
            cols.append(_kmeans_colors(sub, k))
    anchors = np.array([
        [22, 11, 34],     # #160B22 deep plum outline ink
        [43, 20, 74],     # #2B144A deep violet eye iris / shadow
        [72, 38, 128],    # #482680 mid-dark eye iris violet
        [252, 250, 255],  # pure eye/cloth catchlight
        [244, 234, 206],  # warm ivory/cream highlight
        [218, 204, 178],  # warm cream midtone
        [182, 168, 174],  # cool cream shadow
        [255, 244, 156],  # bright gold highlight glint
        [168, 244, 255],  # bright cyan crystal glint
    ], dtype=np.uint8)
    cols.append(anchors)
    return np.unique(np.vstack(cols), axis=0)


def _save_palette_swatch(pal: np.ndarray, out_path: str):
    h, s, v = _rgb_to_hsv_np(pal.astype(np.float32) / 255.0)
    order = np.lexsort((v, np.round(h * 12.0), s < 0.12))
    pal_s = pal[order]
    n = len(pal_s)
    cell = 40
    cols_per_row = 12
    rows = (n + cols_per_row - 1) // cols_per_row
    img = np.full((rows * cell, cols_per_row * cell, 3), 240, dtype=np.uint8)
    for idx, c in enumerate(pal_s):
        rr, cc = idx // cols_per_row, idx % cols_per_row
        img[rr * cell + 2:(rr + 1) * cell - 2, cc * cell + 2:(cc + 1) * cell - 2] = c
    Image.fromarray(img, "RGB").save(out_path)


def _quantize_to_palette(rgb_u8: np.ndarray, mask: np.ndarray, pal: np.ndarray) -> np.ndarray:
    out = rgb_u8.copy()
    pts = rgb_u8[mask].astype(np.float32)
    if len(pts) == 0:
        return out
    p = pal.astype(np.float32)
    diff = pts[:, None, :] - p[None, :, :]
    w = np.array([2.0, 4.0, 3.0], dtype=np.float32)[None, None, :]
    d2 = (diff * diff * w).sum(axis=2)
    out[mask] = pal[np.argmin(d2, axis=1)]
    return out


def _load_depth_m(path: str, z_lo: float, z_hi: float) -> np.ndarray:
    arr = np.array(Image.open(path))
    raw = arr[:, :, 0].astype(np.float32) if arr.ndim == 3 else arr.astype(np.float32)
    norm = raw / (65535.0 if raw.max() > 255.0 else 255.0)
    return z_lo + norm * (z_hi - z_lo)


def _load_normal_vec(path: str, smooth_sigma: float = 0.0) -> np.ndarray:
    arr = np.array(Image.open(path))
    if arr.ndim == 3:
        arr = arr[:, :, :3]
    raw = arr.astype(np.float32)
    scale = 65535.0 if raw.max() > 255.0 else 255.0
    n = (raw / scale) * 2.0 - 1.0
    if smooth_sigma > 0.0:
        for ch in range(3):
            n[:, :, ch] = ndimage.gaussian_filter(n[:, :, ch], sigma=smooth_sigma)
    n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-5)
    return n


def _composite_on_bg(im: Image.Image, bg_rgb=(228, 226, 236)) -> Image.Image:
    bg = Image.new("RGBA", im.size, bg_rgb + (255,))
    return Image.alpha_composite(bg, im.convert("RGBA")).convert("RGB")


def _premult_lanczos(rgba_u8: np.ndarray, size: int) -> np.ndarray:
    """Premultiplied alpha Lanczos resize preventing dark transparent-border halos."""
    f = rgba_u8.astype(np.float32) / 255.0
    pm = f.copy()
    pm[:, :, :3] *= pm[:, :, 3:4]
    chans = []
    for k in range(4):
        im_c = Image.fromarray(np.clip(np.round(pm[:, :, k] * 255.0), 0, 255).astype(np.uint8), "L")
        chans.append(np.array(im_c.resize((size, size), Image.Resampling.LANCZOS), dtype=np.float32) / 255.0)
    out = np.stack(chans, axis=2)
    a = out[:, :, 3:4]
    valid = a[:, :, 0] > 0.02
    out[valid, :3] = np.clip(out[valid, :3] / np.maximum(a[valid], 1e-4), 0.0, 1.0)
    out[~valid, :3] = 0.0
    return np.clip(np.round(out * 255.0), 0, 255).astype(np.uint8)


def _vibrancy_boost(
    rgb_u8: np.ndarray,
    sat_mult: float = 1.18,
    gamma: float = 0.95,
    protect_neutral: bool = False,
) -> np.ndarray:
    rgb01 = rgb_u8.astype(np.float32) / 255.0
    h, s, v = _rgb_to_hsv_np(rgb01)
    skin_like = (h < 0.095) & (s > 0.14) & (s < 0.48) & (v > 0.50)
    cream_or_neutral = (s < 0.27) & (v > 0.55)
    neutral_like = s < (0.18 if protect_neutral else 0.14)
    if protect_neutral:
        sb = np.where(skin_like | neutral_like, 1.00, sat_mult)
    else:
        sb = np.where(skin_like | neutral_like, 1.02, np.where(cream_or_neutral, 0.92, sat_mult))
    s2 = np.clip(s * sb, 0.0, 1.0)
    v2 = np.where(v < 0.45, np.clip(v * 0.90, 0.0, 1.0), np.clip(np.power(np.clip(v, 1e-4, 1.0), gamma), 0.0, 1.0))
    return np.clip(np.round(_hsv_to_rgb_np(h, s2, v2) * 255.0), 0, 255).astype(np.uint8)


def _material_masks(rgb_u8: np.ndarray, profile: str = "witch") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (skin_interior, dark_eye, bright_crystal) protection masks."""
    h, s, v = _rgb_to_hsv_np(rgb_u8.astype(np.float32) / 255.0)
    skin = (h < 0.095) & (s > 0.15) & (s < 0.48) & (v > 0.50)
    if profile == "archer":
        near_skin = ndimage.binary_dilation(skin, iterations=2 if skin.shape[0] <= 128 else 4)
        eye = near_skin & (h >= 0.20) & (h <= 0.44) & (s > 0.32) & (v < 0.62)
        crystal = np.zeros_like(skin)
    elif profile == "knight":
        eye = (h >= 0.54) & (h <= 0.68) & (s > 0.35) & (v < 0.68)
        crystal = np.zeros_like(skin)
    else:
        eye = (h >= 0.65) & (h <= 0.85) & (v < 0.45)
        crystal = (h >= 0.48) & (h <= 0.66) & (v > 0.70)
    return skin, eye, crystal


def process_hd_frame(
    cel_path: str,
    depth_path: str,
    normal_path: str,
    albedo_path: str,
    z_lo: float,
    z_hi: float,
    profile: str = "witch",
) -> Image.Image:
    """Synthesize a razor-sharp hand-inked cel-shaded HD sprite from 4 passes."""
    cel_rgba = np.array(Image.open(cel_path).convert("RGBA"), dtype=np.uint8)
    alb_rgba = np.array(Image.open(albedo_path).convert("RGBA"), dtype=np.uint8)
    depth_m = _load_depth_m(depth_path, z_lo, z_hi)
    norm = _load_normal_vec(normal_path, smooth_sigma=0.8)

    H, W = cel_rgba.shape[:2]
    opaque = cel_rgba[:, :, 3] >= 128

    rgb_vib = _vibrancy_boost(cel_rgba[:, :, :3], sat_mult=1.18, gamma=0.96, protect_neutral=(profile == "knight"))
    rgb_sharp = np.array(
        Image.fromarray(rgb_vib, "RGB").filter(ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=2)),
        dtype=np.uint8,
    )

    skin_m, eye_m, crystal_m = _material_masks(alb_rgba[:, :, :3], profile=profile)
    skin_safe = ndimage.binary_dilation(skin_m, iterations=1) & (~eye_m)

    pad_op = np.pad(opaque, 1, mode="constant", constant_values=False)
    pad_dp = np.pad(depth_m, 1, mode="edge")
    depth_edge = np.zeros_like(opaque)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        nb_dp = pad_dp[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        depth_edge |= opaque & nb_op & ((depth_m - nb_dp) > 0.055)
    depth_edge &= ~(skin_safe | crystal_m)
    depth_edge = ndimage.binary_dilation(depth_edge, iterations=1) & opaque & (~skin_safe)

    pad_n = np.pad(norm, ((1, 1), (1, 1), (0, 0)), mode="edge")
    max_angle = np.zeros((H, W), dtype=np.float32)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        nb_n = pad_n[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        ang = np.where(opaque & nb_op, 1.0 - np.sum(norm * nb_n, axis=2), 0.0)
        max_angle = np.maximum(max_angle, ang)
    crease_edge = opaque & (max_angle > 0.28) & (~skin_safe) & (~crystal_m)

    alb01 = alb_rgba[:, :, :3].astype(np.float32) / 255.0
    pad_a = np.pad(alb01, ((1, 1), (1, 1), (0, 0)), mode="edge")
    max_adiff = np.zeros((H, W), dtype=np.float32)
    lum_a = alb01.mean(axis=2)
    pad_la = np.pad(lum_a, 1, mode="edge")
    darker_side = np.zeros_like(opaque)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        nb_a = pad_a[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        nb_la = pad_la[1 + dy:1 + dy + H, 1 + dx:1 + dx + W]
        d = np.where(opaque & nb_op, np.linalg.norm(alb01 - nb_a, axis=2), 0.0)
        is_edge = d > 0.36
        max_adiff = np.maximum(max_adiff, d)
        darker_side |= is_edge & (lum_a <= nb_la + 0.04)
    albedo_edge = opaque & darker_side & (max_adiff > 0.36) & (~skin_safe) & (~crystal_m)

    ink_rgb = (
        np.array([24, 20, 34], dtype=np.uint8) if profile == "knight"
        else (np.array([22, 18, 28], dtype=np.uint8) if profile == "archer" else np.array([22, 11, 34], dtype=np.uint8))
    )
    ink_tint_a = np.array([10.0, 9.0, 14.0]) if profile in ("knight", "archer") else np.array([10.0, 5.0, 16.0])
    ink_tint_c = np.array([20.0, 18.0, 28.0]) if profile in ("knight", "archer") else np.array([20.0, 10.0, 32.0])
    out_rgb = rgb_sharp.copy()
    if np.any(albedo_edge):
        sel = np.clip(out_rgb[albedo_edge].astype(np.float32) * 0.34 + ink_tint_a, 0, 255).astype(np.uint8)
        out_rgb[albedo_edge] = sel
    if np.any(crease_edge):
        out_rgb[crease_edge] = np.clip(out_rgb[crease_edge].astype(np.float32) * 0.25 + ink_tint_c, 0, 255).astype(np.uint8)
    if np.any(depth_edge):
        out_rgb[depth_edge] = ink_rgb

    dil3 = ndimage.binary_dilation(opaque, iterations=3)
    outer_ring = dil3 & (~opaque)
    out_rgb[outer_ring] = ink_rgb

    final_fg = opaque | outer_ring
    out_rgba = np.zeros((H, W, 4), dtype=np.uint8)
    out_rgba[final_fg, :3] = out_rgb[final_fg]
    out_rgba[opaque, 3] = 255
    dil2 = ndimage.binary_dilation(opaque, iterations=2)
    out_rgba[dil2 & (~opaque), 3] = 255
    out_rgba[dil3 & (~dil2), 3] = 195
    return Image.fromarray(out_rgba, "RGBA")


def process_pixel_frame(
    cel_path: str,
    depth_path: str,
    normal_path: str,
    albedo_path: str,
    pal: np.ndarray,
    z_lo: float,
    z_hi: float,
    pixel_size: int = 64,
    profile: str = "witch",
    golden_ink: bool | None = None,
) -> Image.Image:
    """Downsample 4-pass renders to crisp native pixel art (auto-tunes ink for <=80px / <=60 PPU golden tier vs 128px)."""
    small_tier = (pixel_size <= 80) if golden_ink is None else bool(golden_ink)
    norm_sigma = 0.7 if small_tier else 0.9
    alpha_thresh = 0.42 if small_tier else 0.45
    min_comp = 2 if small_tier else 3
    usm_pct = 140 if small_tier else 145
    depth_thresh = 0.08 if small_tier else 0.060
    crease_thresh = 0.42 if small_tier else 0.34
    albedo_thresh = 0.48 if small_tier else 0.42
    albedo_mult = 0.48 if small_tier else 0.40
    crease_mult = 0.40 if small_tier else 0.34

    cel_512 = np.array(Image.open(cel_path).convert("RGBA"), dtype=np.uint8)
    alb_512 = np.array(Image.open(albedo_path).convert("RGBA"), dtype=np.uint8)
    depth_512 = _load_depth_m(depth_path, z_lo, z_hi)
    norm_512 = _load_normal_vec(normal_path, smooth_sigma=norm_sigma)

    H, W = cel_512.shape[:2]
    f = H // pixel_size
    assert H == W and H == pixel_size * f, f"Expected integer factor from {H} to {pixel_size}"

    a_512 = (cel_512[:, :, 3] >= 128).astype(np.float32)
    a_blk = a_512.reshape(pixel_size, f, pixel_size, f).mean(axis=(1, 3))
    opaque = a_blk >= alpha_thresh

    labeled, ncomp = ndimage.label(opaque, structure=np.ones((3, 3), dtype=int))
    if ncomp > 0:
        counts = np.bincount(labeled.ravel())
        keep = counts >= min_comp
        keep[0] = False
        opaque = keep[labeled]

    d_fg = np.where(a_512 > 0.5, depth_512, 999.0)
    depth_128 = d_fg.reshape(pixel_size, f, pixel_size, f).min(axis=(1, 3))
    depth_128 = np.where(opaque, depth_128, z_hi)

    n_fg = norm_512 * a_512[:, :, None]
    n_128 = n_fg.reshape(pixel_size, f, pixel_size, f, 3).sum(axis=(1, 3))
    n_128 /= np.maximum(np.linalg.norm(n_128, axis=2, keepdims=True), 1e-5)

    cel_128 = _premult_lanczos(cel_512, pixel_size)
    alb_128 = _premult_lanczos(alb_512, pixel_size)

    cel_sharp = np.array(
        Image.fromarray(cel_128[:, :, :3], "RGB").filter(ImageFilter.UnsharpMask(radius=0.8, percent=usm_pct, threshold=2)),
        dtype=np.uint8,
    )
    rgb_pre = _vibrancy_boost(cel_sharp, sat_mult=1.22, gamma=0.95, protect_neutral=(profile == "knight"))

    ink_rgb = (
        np.array([24, 20, 34], dtype=np.uint8) if profile == "knight"
        else (np.array([22, 18, 28], dtype=np.uint8) if profile == "archer" else np.array([22, 11, 34], dtype=np.uint8))
    )
    pal_no_ink = pal[np.any(pal != ink_rgb, axis=1)]
    rgb_q = _quantize_to_palette(rgb_pre, opaque, pal_no_ink)

    skin_m, eye_m, crystal_m = _material_masks(alb_128[:, :, :3], profile=profile)
    skin_safe = skin_m & (~eye_m)

    pad_op = np.pad(opaque, 1, mode="constant", constant_values=False)
    pad_dp = np.pad(depth_128, 1, mode="edge")
    depth_edge = np.zeros_like(opaque)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        nb_dp = pad_dp[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        depth_edge |= opaque & nb_op & ((depth_128 - nb_dp) > depth_thresh)
    depth_edge &= ~(skin_safe | crystal_m)

    pad_n = np.pad(n_128, ((1, 1), (1, 1), (0, 0)), mode="edge")
    lum_c = cel_128[:, :, :3].astype(np.float32).mean(axis=2) / 255.0
    pad_lc = np.pad(lum_c, 1, mode="edge")
    crease_edge = np.zeros_like(opaque)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        nb_n = pad_n[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        nb_lc = pad_lc[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        ang = np.where(opaque & nb_op, 1.0 - np.sum(n_128 * nb_n, axis=2), 0.0)
        crease_edge |= (ang > crease_thresh) & (lum_c <= nb_lc + 0.03)
    crease_edge &= ~(skin_safe | crystal_m)

    alb01 = alb_128[:, :, :3].astype(np.float32) / 255.0
    pad_a = np.pad(alb01, ((1, 1), (1, 1), (0, 0)), mode="edge")
    lum_a = alb01.mean(axis=2)
    pad_la = np.pad(lum_a, 1, mode="edge")
    albedo_edge = np.zeros_like(opaque)
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        nb_op = pad_op[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        nb_a = pad_a[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        nb_la = pad_la[1 + dy:1 + dy + pixel_size, 1 + dx:1 + dx + pixel_size]
        d = np.where(opaque & nb_op, np.linalg.norm(alb01 - nb_a, axis=2), 0.0)
        albedo_edge |= (d > albedo_thresh) & (lum_a <= nb_la + 0.03)
    albedo_edge &= ~(skin_safe | crystal_m)

    ink_tint_a = np.array([10.0, 9.0, 14.0]) if profile in ("knight", "archer") else np.array([10.0, 5.0, 16.0])
    ink_tint_c = np.array([14.0, 12.0, 20.0]) if profile in ("knight", "archer") else np.array([14.0, 7.0, 22.0])
    iris_rgb = (
        np.array([28, 36, 62], dtype=np.uint8) if profile == "knight"
        else (np.array([38, 86, 42], dtype=np.uint8) if profile == "archer" else np.array([43, 20, 74], dtype=np.uint8))
    )
    if np.any(albedo_edge):
        sel = np.clip(rgb_q[albedo_edge].astype(np.float32) * albedo_mult + ink_tint_a, 0, 255).astype(np.uint8)
        rgb_q[albedo_edge] = _quantize_to_palette(sel, np.ones(len(sel), dtype=bool), pal)
    if np.any(crease_edge):
        sel_c = np.clip(rgb_q[crease_edge].astype(np.float32) * crease_mult + ink_tint_c, 0, 255).astype(np.uint8)
        rgb_q[crease_edge] = _quantize_to_palette(sel_c, np.ones(len(sel_c), dtype=bool), pal)
    if np.any(depth_edge):
        rgb_q[depth_edge] = ink_rgb

    if np.any(eye_m & opaque):
        ev = alb_128[:, :, :3][eye_m & opaque].astype(np.float32).mean(axis=1)
        dark_iris = np.zeros_like(opaque)
        dark_iris[eye_m & opaque] = ev < 120.0
        rgb_q[dark_iris] = iris_rgb

    nb4 = pad_op[:-2, 1:-1] | pad_op[2:, 1:-1] | pad_op[1:-1, :-2] | pad_op[1:-1, 2:]
    outer_ring = nb4 & (~opaque)
    rgb_q[outer_ring] = ink_rgb

    final_fg = opaque | outer_ring
    out_rgba = np.zeros((pixel_size, pixel_size, 4), dtype=np.uint8)
    out_rgba[final_fg, :3] = rgb_q[final_fg]
    out_rgba[final_fg, 3] = 255
    return Image.fromarray(out_rgba, "RGBA")


def _run_multi_direction(args, directions: list[str], pixel_size: int):
    hd_root = os.path.join(args.out_dir, f"{args.prefix}_seq_hd")
    px_root = os.path.join(args.out_dir, f"{args.prefix}_seq_pixel")
    if not args.pixel_only:
        os.makedirs(hd_root, exist_ok=True)
    os.makedirs(px_root, exist_ok=True)

    pal = extract_concept_palette(args.concept, profile=args.palette_profile)
    _save_palette_swatch(pal, os.path.join(px_root, "palette_swatch.png"))
    print(f"LOCKED_PALETTE colors={len(pal)} profile={args.palette_profile} dirs={directions} px={pixel_size} pixel_only={args.pixel_only}", flush=True)

    hd_by_dir = {}
    px_by_dir = {}
    for d in directions:
        dir_tmp = os.path.join(args.tmp_dir, d)
        dir_hd = os.path.join(hd_root, d)
        dir_px = os.path.join(px_root, d)
        if not args.pixel_only:
            os.makedirs(dir_hd, exist_ok=True)
        os.makedirs(dir_px, exist_ok=True)
        h_list, p_list = [], []
        for i in range(args.frames):
            cp = os.path.join(dir_tmp, f"raw_cel_{i:02d}.png")
            dp = os.path.join(dir_tmp, f"raw_depth_{i:02d}.png")
            np_p = os.path.join(dir_tmp, f"raw_normal_{i:02d}.png")
            ap = os.path.join(dir_tmp, f"raw_albedo_{i:02d}.png")

            hd_frame_path = os.path.join(dir_hd, f"{args.prefix}_{d}_{i:02d}.png")
            if args.pixel_only:
                if os.path.exists(hd_frame_path):
                    him = Image.open(hd_frame_path).convert("RGBA")
                else:
                    him = Image.open(cp).convert("RGBA")
            else:
                him = process_hd_frame(cp, dp, np_p, ap, z_lo=args.z_lo, z_hi=args.z_hi, profile=args.palette_profile)
                him.save(hd_frame_path)
            h_list.append(him)

            pim = process_pixel_frame(
                cp, dp, np_p, ap, pal, z_lo=args.z_lo, z_hi=args.z_hi,
                pixel_size=pixel_size, profile=args.palette_profile,
                golden_ink=getattr(args, "golden_ink", None),
            )
            pim.save(os.path.join(dir_px, f"{args.prefix}_{d}_{i:02d}.png"))
            p_list.append(pim)
        hd_by_dir[d] = h_list
        px_by_dir[d] = p_list

    # 1. 4-row x N-col HD sheet (256x256 per cell) unless --pixel-only
    if not args.pixel_only:
        c_hd = hd_by_dir[directions[0]][0].width
        hd_sheet = Image.new("RGBA", (c_hd * args.frames, c_hd * len(directions)), (0, 0, 0, 0))
        for ri, d in enumerate(directions):
            for ci, him in enumerate(hd_by_dir[d]):
                hd_sheet.paste(him.resize((c_hd, c_hd), Image.Resampling.LANCZOS), (ci * c_hd, ri * c_hd))
        hd_sheet.save(os.path.join(hd_root, f"{args.prefix}_hd_4dir_sheet.png"))

    # 2. 4-row x N-col Native Pixel sheet + 2x preview (matches game scale=2 display)
    pw, ph = pixel_size, pixel_size
    px_sheet = Image.new("RGBA", (pw * args.frames, ph * len(directions)), (0, 0, 0, 0))
    px_sheet_x2 = Image.new("RGB", (pw * 2 * args.frames, ph * 2 * len(directions)), (228, 226, 236))
    for ri, d in enumerate(directions):
        for ci, pim in enumerate(px_by_dir[d]):
            px_sheet.paste(pim, (ci * pw, ri * ph))
            px_sheet_x2.paste(_composite_on_bg(pim.resize((pw * 2, ph * 2), Image.Resampling.NEAREST)), (ci * pw * 2, ri * ph * 2))
    px_sheet.save(os.path.join(px_root, f"{args.prefix}_px_4dir_sheet.png"))
    px_sheet_x2.save(os.path.join(px_root, f"{args.prefix}_px_4dir_sheet_x2.png"))

    # 3. 2x2 Simultaneous 4-Direction Looping GIFs
    dur_ms = int(round(1000.0 / float(args.fps)))
    g_cell = 256
    g_px = pw * 2
    order_2x2 = directions[:4]
    hd_gif_frames, px_gif_frames = [], []
    for i in range(args.frames):
        gp = Image.new("RGB", (g_px * 2, g_px * 2), (228, 226, 236))
        if not args.pixel_only:
            gh = Image.new("RGB", (g_cell * 2, g_cell * 2), (228, 226, 236))
        for idx_d, d in enumerate(order_2x2):
            rr, cc = idx_d // 2, idx_d % 2
            if not args.pixel_only:
                gh.paste(_composite_on_bg(hd_by_dir[d][i].resize((g_cell, g_cell), Image.Resampling.LANCZOS)), (cc * g_cell, rr * g_cell))
            gp.paste(_composite_on_bg(px_by_dir[d][i].resize((g_px, g_px), Image.Resampling.NEAREST)), (cc * g_px, rr * g_px))
        if not args.pixel_only:
            hd_gif_frames.append(gh.quantize(colors=256, method=Image.Quantize.FASTOCTREE))
        px_gif_frames.append(gp.convert("P", palette=Image.Palette.ADAPTIVE, colors=64))
    if not args.pixel_only:
        hd_gif_frames[0].save(
            os.path.join(args.out_dir, f"{args.prefix}_hd_4dir.gif"),
            save_all=True, append_images=hd_gif_frames[1:], duration=dur_ms, loop=0, optimize=True,
        )
    px_gif_frames[0].save(
        os.path.join(args.out_dir, f"{args.prefix}_pixel_4dir_x2.gif"),
        save_all=True, append_images=px_gif_frames[1:], duration=dur_ms, loop=0,
    )

    # 4. 4-Direction Style Comparison (4 rows = dirs; 4 cols = HD f0, HD f_b, Pixel f0, Pixel f_b)
    c2 = max(128, pw * 2)
    f_b = min(args.compare_frame, args.frames - 1)
    comp = Image.new("RGB", (c2 * 4 + 8, c2 * len(directions)), (165, 165, 175))
    for ri, d in enumerate(directions):
        comp.paste(_composite_on_bg(hd_by_dir[d][0].resize((c2, c2), Image.Resampling.LANCZOS)), (0, ri * c2))
        comp.paste(_composite_on_bg(hd_by_dir[d][f_b].resize((c2, c2), Image.Resampling.LANCZOS)), (c2, ri * c2))
        comp.paste(_composite_on_bg(px_by_dir[d][0].resize((c2, c2), Image.Resampling.NEAREST)), (c2 * 2 + 8, ri * c2))
        comp.paste(_composite_on_bg(px_by_dir[d][f_b].resize((c2, c2), Image.Resampling.NEAREST)), (c2 * 3 + 8, ri * c2))
    comp_path = os.path.join(args.out_dir, f"{args.prefix}_4dir_compare.png")
    comp.save(comp_path)
    print("PIXEL_POSTPROCESS_4DIR_OK", json.dumps({"compare": comp_path}, ensure_ascii=False), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--tmp-dir", required=True)
    p.add_argument("--concept", required=True)
    p.add_argument("--prefix", default="idle")
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--fps", type=int, default=8)
    p.add_argument("--compare-frame", type=int, default=2, help="Second frame index used in *_4dir_compare.png")
    p.add_argument("--z-lo", type=float, default=2.2)
    p.add_argument("--z-hi", type=float, default=4.2)
    p.add_argument("--palette-profile", default="witch", choices=("witch", "knight", "archer"))
    p.add_argument("--pixel-only", action="store_true", help="Only update pixel outputs, keeping existing *_seq_hd intact")
    args = p.parse_args()

    meta_path = os.path.join(args.tmp_dir, "sprite_meta.json")
    pixel_size = 64
    directions = None
    args.golden_ink = None
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as mf:
            meta = json.load(mf)
        args.z_lo = float(meta.get("z_lo", args.z_lo))
        args.z_hi = float(meta.get("z_hi", args.z_hi))
        args.frames = int(meta.get("frames", args.frames))
        pixel_size = int(meta.get("pixel_size", 64))
        directions = meta.get("directions")
        ortho = meta.get("ortho_scale")
        if ortho and float(ortho) > 0:
            args.golden_ink = (pixel_size <= 80) or ((float(pixel_size) / float(ortho)) <= 60.0)

    if directions:
        _run_multi_direction(args, directions, pixel_size)
        return

    hd_dir = os.path.join(args.out_dir, "idle_seq_hd")
    px_dir = os.path.join(args.out_dir, "idle_seq_pixel")
    os.makedirs(hd_dir, exist_ok=True)
    os.makedirs(px_dir, exist_ok=True)

    pal = extract_concept_palette(args.concept, profile=args.palette_profile)
    _save_palette_swatch(pal, os.path.join(px_dir, "palette_swatch.png"))
    print(f"LOCKED_PALETTE colors={len(pal)} profile={args.palette_profile}", flush=True)

    hd_frames = []
    px_frames = []
    for i in range(args.frames):
        cp = os.path.join(args.tmp_dir, f"raw_cel_{i:02d}.png")
        dp = os.path.join(args.tmp_dir, f"raw_depth_{i:02d}.png")
        np_p = os.path.join(args.tmp_dir, f"raw_normal_{i:02d}.png")
        ap = os.path.join(args.tmp_dir, f"raw_albedo_{i:02d}.png")

        him = process_hd_frame(cp, dp, np_p, ap, z_lo=args.z_lo, z_hi=args.z_hi, profile=args.palette_profile)
        him.save(os.path.join(hd_dir, f"idle_hd_{i:02d}.png"))
        hd_frames.append(him)

        pim = process_pixel_frame(
            cp, dp, np_p, ap, pal, z_lo=args.z_lo, z_hi=args.z_hi,
            pixel_size=pixel_size, profile=args.palette_profile,
        )
        pim.save(os.path.join(px_dir, f"idle_px_{i:02d}.png"))
        px_frames.append(pim)

    hw, hh = hd_frames[0].size
    hd_sheet = Image.new("RGBA", (hw * args.frames, hh), (0, 0, 0, 0))
    for i, him in enumerate(hd_frames):
        hd_sheet.paste(him, (i * hw, 0))
    hd_sheet.save(os.path.join(hd_dir, "idle_hd_sheet.png"))

    dur_ms = int(round(1000.0 / float(args.fps)))
    hd_gif_ims = [
        _composite_on_bg(him.resize((384, 384), Image.Resampling.LANCZOS)).quantize(colors=256, method=Image.Quantize.FASTOCTREE)
        for him in hd_frames
    ]
    hd_gif_ims[0].save(
        os.path.join(args.out_dir, "idle_hd.gif"),
        save_all=True, append_images=hd_gif_ims[1:], duration=dur_ms, loop=0, optimize=True,
    )

    pw, ph = px_frames[0].size
    px_sheet = Image.new("RGBA", (pw * args.frames, ph), (0, 0, 0, 0))
    for i, pim in enumerate(px_frames):
        px_sheet.paste(pim, (i * pw, 0))
    px_sheet.save(os.path.join(px_dir, "idle_px_sheet.png"))

    px_sheet_x4 = Image.new("RGB", (pw * 4 * args.frames, ph * 4), (228, 226, 236))
    for i, pim in enumerate(px_frames):
        up = pim.resize((pw * 4, ph * 4), Image.Resampling.NEAREST)
        px_sheet_x4.paste(_composite_on_bg(up), (i * pw * 4, 0))
    px_sheet_x4.save(os.path.join(px_dir, "idle_px_sheet_x4.png"))

    px_gif_ims = [
        _composite_on_bg(pim.resize((pw * 4, ph * 4), Image.Resampling.NEAREST)).convert("P", palette=Image.Palette.ADAPTIVE, colors=64)
        for pim in px_frames
    ]
    px_gif_ims[0].save(
        os.path.join(args.out_dir, "idle_pixel_x4.gif"),
        save_all=True, append_images=px_gif_ims[1:], duration=dur_ms, loop=0,
    )

    cell = hw
    c_im = Image.open(args.concept).convert("RGBA")
    c_arr = np.array(c_im)
    fg = (c_arr[:, :, 3] > 20) & ~((c_arr[:, :, 0] > 245) & (c_arr[:, :, 1] > 245) & (c_arr[:, :, 2] > 245))
    ys, xs = np.where(fg)
    y0, y1, x0, x1 = max(0, int(ys.min()) - 14), min(c_im.height, int(ys.max()) + 15), max(0, int(xs.min()) - 14), min(c_im.width, int(xs.max()) + 15)
    c_crop = c_im.crop((x0, y0, x1, y1))
    side = max(c_crop.size)
    c_sq = Image.new("RGBA", (side, side), (255, 255, 255, 255))
    c_sq.paste(c_crop, ((side - c_crop.width) // 2, (side - c_crop.height) // 2), c_crop)
    p_concept = c_sq.resize((cell, cell), Image.Resampling.NEAREST).convert("RGB")
    p_hd = _composite_on_bg(hd_frames[0])
    p_px = _composite_on_bg(px_frames[0].resize((cell, cell), Image.Resampling.NEAREST))

    sep = 8
    comp = Image.new("RGB", (cell * 3 + sep * 2, cell), (165, 165, 175))
    comp.paste(p_concept, (0, 0))
    comp.paste(p_hd, (cell + sep, 0))
    comp.paste(p_px, ((cell + sep) * 2, 0))
    comp.save(os.path.join(args.out_dir, "idle_style_compare.png"))

    c2 = pw * 2
    strip2 = Image.new("RGB", (c2 * args.frames, c2 * 2 + 6), (170, 170, 180))
    for i in range(args.frames):
        strip2.paste(_composite_on_bg(hd_frames[i].resize((c2, c2), Image.Resampling.LANCZOS)), (i * c2, 0))
        strip2.paste(_composite_on_bg(px_frames[i].resize((c2, c2), Image.Resampling.NEAREST)), (i * c2, c2 + 6))
    strip2.save(os.path.join(args.out_dir, "idle_8frame_compare.png"))

    print("PIXEL_POSTPROCESS_V2_OK", json.dumps({
        "hd_size": f"{hw}x{hh}",
        "px_size": f"{pw}x{ph}",
        "style_compare": os.path.join(args.out_dir, "idle_style_compare.png"),
        "frame_compare": os.path.join(args.out_dir, "idle_8frame_compare.png"),
    }, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
