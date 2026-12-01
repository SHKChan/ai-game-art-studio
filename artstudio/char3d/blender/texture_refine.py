# -*- coding: utf-8 -*-
"""Vectorized 3D-to-UV rasterizer and concept-faithful albedo refinements for purple-witch:
1. Upscale body BaseColor 1024 -> 2048 and project crisp golden Greek-key meander along the cloak hem.
2. Shift the downward-facing hat brim lining from cream to cool lavender-grey.
3. Lift staff gold metal (head, collar rings, bottom cap) to bright concept gold and boost sapphire glow.
"""

import numpy as np
import bpy


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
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


def _hsv_to_rgb(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    h6 = (h % 1.0) * 6.0
    i = np.floor(h6).astype(np.int32) % 6
    f = h6 - np.floor(h6)
    p, q, t = v * (1.0 - s), v * (1.0 - f * s), v * (1.0 - (1.0 - f) * s)
    out = np.empty(h.shape + (3,), dtype=np.float32)
    for k, vals in enumerate(((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))):
        m = i == k
        out[m] = np.stack([vals[0][m], vals[1][m], vals[2][m]], -1)
    return np.clip(out, 0.0, 1.0)


def _find_base_color_image(ob: bpy.types.Object) -> bpy.types.Image:
    for s in ob.material_slots:
        mat = s.material
        if not (mat and mat.node_tree):
            continue
        for nd in mat.node_tree.nodes:
            if nd.type == "BSDF_PRINCIPLED":
                bc = nd.inputs.get("Base Color")
                if bc and bc.is_linked and bc.links[0].from_node.type == "TEX_IMAGE":
                    return bc.links[0].from_node.image
    raise RuntimeError(f"Base Color TEX_IMAGE not found on {ob.name}")


def upscale_blender_image(im: bpy.types.Image, new_w: int, new_h: int):
    """Upscale a Blender image in-place and confirm exact target resolution."""
    if tuple(im.size) != (new_w, new_h):
        im.scale(new_w, new_h)
        im.update()
    assert tuple(im.size) == (new_w, new_h), f"Expected {(new_w, new_h)}, got {tuple(im.size)}"


def rasterize_uv_3d(
    ob: bpy.types.Object,
    width: int,
    height: int,
    dilate_iters: int = 4,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Rasterize world-space vertex positions & normals into UV space (bottom-up rows matching im.pixels)."""
    me = ob.data
    me.calc_loop_triangles()
    uv_layer = me.uv_layers.active
    if uv_layer is None:
        raise RuntimeError(f"{ob.name} has no active UV layer")

    nv = len(me.vertices)
    nl = len(me.loops)
    nt = len(me.loop_triangles)

    v_co = np.empty(nv * 3, dtype=np.float32)
    v_no = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get("co", v_co)
    me.vertices.foreach_get("normal", v_no)
    v_co = v_co.reshape(-1, 3)
    v_no = v_no.reshape(-1, 3)

    # Apply object world transform if non-identity
    mat = np.array(ob.matrix_world, dtype=np.float32)
    if not np.allclose(mat, np.eye(4), atol=1e-5):
        v_co = v_co @ mat[:3, :3].T + mat[:3, 3]
        nmat = np.linalg.inv(mat[:3, :3]).T
        v_no = v_no @ nmat.T
        v_no /= np.maximum(np.linalg.norm(v_no, axis=1, keepdims=True), 1e-6)

    uv_flat = np.empty(nl * 2, dtype=np.float32)
    uv_layer.data.foreach_get("uv", uv_flat)
    uv_flat = uv_flat.reshape(-1, 2)

    tri_loops = np.empty(nt * 3, dtype=np.int32)
    tri_verts = np.empty(nt * 3, dtype=np.int32)
    me.loop_triangles.foreach_get("loops", tri_loops)
    me.loop_triangles.foreach_get("vertices", tri_verts)
    tri_loops = tri_loops.reshape(-1, 3)
    tri_verts = tri_verts.reshape(-1, 3)

    t_uv = uv_flat[tri_loops]  # (nt, 3, 2)
    px = t_uv[:, :, 0] * float(width)
    py = t_uv[:, :, 1] * float(height)

    x0 = np.clip(np.floor(px.min(axis=1)).astype(np.int32), 0, width - 1)
    x1 = np.clip(np.ceil(px.max(axis=1)).astype(np.int32), 0, width - 1)
    y0 = np.clip(np.floor(py.min(axis=1)).astype(np.int32), 0, height - 1)
    y1 = np.clip(np.ceil(py.max(axis=1)).astype(np.int32), 0, height - 1)

    pos_map = np.zeros((height, width, 3), dtype=np.float32)
    norm_map = np.zeros((height, width, 3), dtype=np.float32)
    valid = np.zeros((height, width), dtype=bool)

    for ti in range(nt):
        ix0, ix1, iy0, iy1 = int(x0[ti]), int(x1[ti]), int(y0[ti]), int(y1[ti])
        if ix1 < ix0 or iy1 < iy0:
            continue
        ax, ay = float(px[ti, 0]), float(py[ti, 0])
        bx, by = float(px[ti, 1]), float(py[ti, 1])
        cx, cy = float(px[ti, 2]), float(py[ti, 2])
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) < 1e-6:
            continue

        xs = np.arange(ix0, ix1 + 1, dtype=np.float32) + 0.5
        ys = np.arange(iy0, iy1 + 1, dtype=np.float32) + 0.5
        gx, gy = np.meshgrid(xs, ys)
        w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / denom
        w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
        if not np.any(inside):
            continue

        v0, v1, v2 = tri_verts[ti]
        p_tri = w0[inside, None] * v_co[v0] + w1[inside, None] * v_co[v1] + w2[inside, None] * v_co[v2]
        n_tri = w0[inside, None] * v_no[v0] + w1[inside, None] * v_no[v1] + w2[inside, None] * v_no[v2]
        n_tri /= np.maximum(np.linalg.norm(n_tri, axis=1, keepdims=True), 1e-6)

        sub_pos = pos_map[iy0:iy1 + 1, ix0:ix1 + 1]
        sub_norm = norm_map[iy0:iy1 + 1, ix0:ix1 + 1]
        sub_val = valid[iy0:iy1 + 1, ix0:ix1 + 1]
        sub_pos[inside] = p_tri
        sub_norm[inside] = n_tri
        sub_val[inside] = True

    # Dilate into UV island padding to prevent seam bleeding
    for _ in range(dilate_iters):
        empty = ~valid
        if not np.any(empty):
            break
        new_valid = valid.copy()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sy_s = slice(max(0, dy), height + min(0, dy))
            sy_d = slice(max(0, -dy), height + min(0, -dy))
            sx_s = slice(max(0, dx), width + min(0, dx))
            sx_d = slice(max(0, -dx), width + min(0, -dx))
            fill = empty[sy_d, sx_d] & valid[sy_s, sx_s]
            if np.any(fill):
                pos_map[sy_d, sx_d][fill] = pos_map[sy_s, sx_s][fill]
                norm_map[sy_d, sx_d][fill] = norm_map[sy_s, sx_s][fill]
                new_valid[sy_d, sx_d][fill] = True
                empty[sy_d, sx_d][fill] = False
        valid = new_valid

    return pos_map, norm_map, valid


# Authentic 9x7 continuous Greek-key meander cell (uniform 1-unit stroke & 1-unit gap)
_MEANDER_GRID = np.array([
    [1, 1, 1, 1, 1, 1, 0, 1, 1],  # row 0 (bottom bridge across cells)
    [1, 0, 0, 0, 0, 1, 0, 1, 0],
    [1, 0, 1, 1, 0, 1, 0, 1, 0],  # inner hook
    [1, 0, 1, 0, 0, 1, 0, 1, 0],
    [1, 0, 1, 1, 1, 1, 0, 1, 0],  # inner top
    [1, 0, 0, 0, 0, 0, 0, 1, 0],
    [1, 1, 1, 1, 1, 1, 1, 1, 0],  # row 6 (top bar)
], dtype=np.float32)


def _sample_meander(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Evaluate 2x2 supersampled Greek-key meander pattern for u,v in [0, 1)."""
    acc = np.zeros_like(u, dtype=np.float32)
    offsets = ((-0.025, -0.025), (0.025, -0.025), (-0.025, 0.025), (0.025, 0.025))
    for du, dv in offsets:
        uu = (u + du) % 1.0
        vv = np.clip(v + dv, 0.0, 0.999)
        ci = np.clip((uu * 9.0).astype(np.int32), 0, 8)
        ri = np.clip((vv * 7.0).astype(np.int32), 0, 6)
        acc += _MEANDER_GRID[ri, ci]
    return acc * 0.25


def refine_purple_witch_body(body_ob: bpy.types.Object):
    """Upscale body BaseColor to 2048x2048, recolor hat brim underside, and paint crisp cloak hem meander."""
    im = _find_base_color_image(body_ob)
    upscale_blender_image(im, 2048, 2048)
    w, h_px = im.size
    pos_map, norm_map, valid = rasterize_uv_3d(body_ob, w, h_px, dilate_iters=4)

    pix = np.empty(w * h_px * 4, dtype=np.float32)
    im.pixels.foreach_get(pix)
    arr = pix.reshape(h_px, w, 4)

    x, y, z = pos_map[..., 0], pos_map[..., 1], pos_map[..., 2]
    nx, ny, nz = norm_map[..., 0], norm_map[..., 1], norm_map[..., 2]
    h, s, v = _rgb_to_hsv(arr[..., :3])

    # 1. Cool lavender-grey hat brim underside
    r_head = np.hypot(x, y + 0.02)
    brim_geom = valid & (z >= 0.785) & (z <= 1.045) & (r_head >= 0.125) & (nz < -0.32)
    # Exclude hanging brooch feather tips on character's right side
    brim_geom &= ~((x < -0.17) & (z < 0.835))
    # Only target cream/neutral underside pixels, leaving gold rim and purple exterior intact
    cream_w = np.clip((0.36 - s) / 0.14, 0.0, 1.0) * np.clip((v - 0.30) / 0.15, 0.0, 1.0)
    w_brim = brim_geom.astype(np.float32) * cream_w
    bm = w_brim > 0.01
    if np.any(bm):
        h_t = np.full_like(h[bm], 0.745)
        s_t = np.full_like(s[bm], 0.16)
        v_t = np.clip(v[bm] * 0.84, 0.34, 0.78)
        rgb_t = _hsv_to_rgb(h_t, s_t, v_t)
        wb = w_brim[bm, None]
        arr[..., :3][bm] = arr[..., :3][bm] * (1.0 - wb) + rgb_t * wb
    print(f"REFINE_BRIM_UNDERSIDE px={int(bm.sum())}", flush=True)

    # 2. Crisp golden Greek-key meander along outer cloak hem
    co = np.array([(body_ob.matrix_world @ vt.co)[:] for vt in body_ob.data.vertices], dtype=np.float32)
    r_co = np.hypot(co[:, 0], co[:, 1])
    hem_pts = co[(co[:, 2] >= 0.09) & (co[:, 2] <= 0.25) & (r_co > 0.14)]
    hem_ang = np.arctan2(hem_pts[:, 0], -hem_pts[:, 1])

    nbins = 72
    edges = np.linspace(-np.pi, np.pi, nbins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    z_bins = np.full(nbins, np.nan, dtype=np.float32)
    r_bins = np.full(nbins, np.nan, dtype=np.float32)
    for bi in range(nbins):
        m = (hem_ang >= edges[bi]) & (hem_ang < edges[bi + 1])
        if np.any(m):
            z_bins[bi] = float(np.percentile(hem_pts[m, 2], 5))
            r_bins[bi] = float(np.percentile(np.hypot(hem_pts[m, 0], hem_pts[m, 1]), 90))
    # Fill any empty front-gap bins by circular interpolation
    ok_b = ~np.isnan(z_bins)
    if np.any(ok_b):
        z_bins = np.interp(np.arange(nbins), np.where(ok_b)[0], z_bins[ok_b], period=nbins)
        r_bins = np.interp(np.arange(nbins), np.where(ok_b)[0], r_bins[ok_b], period=nbins)
        for _ in range(2):
            z_bins = 0.2 * np.roll(z_bins, -1) + 0.6 * z_bins + 0.2 * np.roll(z_bins, 1)
            r_bins = 0.2 * np.roll(r_bins, -1) + 0.6 * r_bins + 0.2 * np.roll(r_bins, 1)

    # Symmetric arc length from front (ang = 0) outward
    half = nbins // 2
    d_ang = 2.0 * np.pi / float(nbins)
    r_sym = 0.5 * (r_bins + r_bins[::-1])
    s_half = np.cumsum(r_sym[half:] * d_ang)
    s_bins = np.concatenate([s_half[::-1], s_half])

    ang_map = np.arctan2(x, -y)
    # Periodic wrap for linear interpolation on centers
    ang_ext = np.concatenate([centers[-1:] - 2 * np.pi, centers, centers[:1] + 2 * np.pi])
    z_ext = np.concatenate([z_bins[-1:], z_bins, z_bins[:1]])
    s_ext = np.concatenate([s_bins[-1:], s_bins, s_bins[:1]])

    z_hem = np.interp(ang_map, ang_ext, z_ext)
    s_arc = np.interp(ang_map, ang_ext, s_ext)

    r_map = np.hypot(x, y)
    radial_dot = (nx * x + ny * y) / np.maximum(r_map, 1e-4)
    abs_ang_deg = np.degrees(np.abs(ang_map))
    dz = z - z_hem

    hem_band = valid & (r_map > 0.145) & (abs_ang_deg >= 34.0) & (radial_dot > 0.18) & (dz >= -0.004) & (dz <= 0.068)
    hm = hem_band
    if np.any(hm):
        t = (dz[hm] - 0.002) / 0.058
        cell_len = 0.056  # ~22 crisp meander repeats around the cloak skirt
        u = (s_arc[hm] / cell_len) % 1.0

        gold_mask = np.zeros_like(t, dtype=np.float32)
        gold_mask[t < 0.14] = 1.0
        mid_m = (t >= 0.22) & (t <= 0.78)
        gold_mask[mid_m] = _sample_meander(u[mid_m], (t[mid_m] - 0.22) / 0.56)
        top_m = (t >= 0.86) & (t <= 0.96)
        gold_mask[top_m] = 1.0

        # Smooth fade at top border & front cloak opening edge
        alpha = np.ones_like(t, dtype=np.float32)
        alpha *= np.clip((abs_ang_deg[hm] - 34.0) / 3.0, 0.0, 1.0)
        fade_top = t > 0.96
        alpha[fade_top] *= np.clip((1.05 - t[fade_top]) / 0.09, 0.0, 1.0)
        alpha[t < 0.0] *= np.clip((t[t < 0.0] + 0.08) / 0.08, 0.0, 1.0)

        orig_rgb = arr[..., :3][hm]
        orig_lum = np.clip(orig_rgb.mean(axis=-1), 0.18, 0.95)
        shade_mod = 0.82 + 0.22 * ((orig_lum - 0.20) / 0.70)
        shade_mod = np.clip(shade_mod, 0.78, 1.08)[:, None]

        gold_col = np.array([0.96, 0.77, 0.21], dtype=np.float32)[None, :] * shade_mod
        indigo_col = np.array([0.17, 0.10, 0.44], dtype=np.float32)[None, :] * np.clip(shade_mod * 0.98, 0.80, 1.05)

        pat_col = indigo_col * (1.0 - gold_mask[:, None]) + gold_col * gold_mask[:, None]
        arr[..., :3][hm] = np.clip(orig_rgb * (1.0 - alpha[:, None]) + pat_col * alpha[:, None], 0.0, 1.0)
    print(f"REFINE_CLOAK_HEM px={int(hm.sum())}", flush=True)

    im.pixels.foreach_set(arr.ravel())
    im.update()
    im.pack()


def refine_purple_witch_staff(staff_ob: bpy.types.Object):
    """Spatially isolate staff gold head/rings/foot cap from wood shaft and brighten gold & sapphire."""
    im = _find_base_color_image(staff_ob)
    w, h_px = im.size
    pos_map, _, valid = rasterize_uv_3d(staff_ob, w, h_px, dilate_iters=4)

    pix = np.empty(w * h_px * 4, dtype=np.float32)
    im.pixels.foreach_get(pix)
    arr = pix.reshape(h_px, w, 4)

    x, y, z = pos_map[..., 0], pos_map[..., 1], pos_map[..., 2]
    r_xy = np.hypot(x, y)
    h, s, v = _rgb_to_hsv(arr[..., :3])

    # Blue sapphire orb & hanging teardrop crystal
    w_blue = np.where((h >= 0.46) & (h <= 0.76), np.clip((s - 0.12) / 0.16, 0.0, 1.0), 0.0)
    bm = valid & (w_blue > 0.05)
    if np.any(bm):
        hb = h[bm] * 0.50 + 0.565 * 0.50
        sb = np.clip(s[bm] * 1.45 + 0.14, 0.0, 0.96)
        vb = np.clip(np.power(np.clip(v[bm], 1e-4, 1.0), 0.65) * 1.32, 0.0, 1.0)
        rgb_b = _hsv_to_rgb(hb, sb, vb)
        wb = w_blue[bm, None]
        arr[..., :3][bm] = arr[..., :3][bm] * (1.0 - wb) + rgb_b * wb

    # Grip-invariant normalized height along staff (0=bottom tip, 1=top finial)
    vz = np.array([vt.co.z for vt in staff_ob.data.vertices], dtype=np.float32)
    z_min, z_max = float(vz.min()), float(vz.max())
    z_rel = (z - z_min) / max(1e-4, z_max - z_min)
    is_head_or_cap = (z_rel >= 0.510) | (z_rel <= 0.095)
    is_ring = (z_rel > 0.095) & (z_rel < 0.510) & (r_xy > 0.0205)
    w_metal = (valid & (is_head_or_cap | is_ring)).astype(np.float32) * (1.0 - w_blue)
    mm = w_metal > 0.05
    if np.any(mm):
        hg = h[mm] * 0.22 + 0.118 * 0.78
        sg = np.clip(s[mm] * 1.65 + 0.22, 0.52, 0.88)
        vg = np.clip(np.power(np.clip(v[mm], 1e-4, 1.0), 0.58) * 1.48, 0.30, 0.98)
        rgb_g = _hsv_to_rgb(hg, sg, vg)
        wm = w_metal[mm, None]
        arr[..., :3][mm] = arr[..., :3][mm] * (1.0 - wm) + rgb_g * wm

    im.pixels.foreach_set(arr.ravel())
    im.update()
    im.pack()
    print(f"REFINE_STAFF metal_px={int(mm.sum())} blue_px={int(bm.sum())}", flush=True)
