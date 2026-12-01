# -*- coding: utf-8 -*-
"""Full NPR Stylization Pipeline:
Clean Multi-View Base Mesh + Cloak Weight Locking + HSV Albedo Grading
+ Smoothed Outline Normals + Engine-Ready GLB (exported before NPR_Toon)
+ Reversible 3-Band NPR Cel Shading + Inverted-Hull Outlines + 3D-to-Pixel Preview.
"""

import os
import sys
import bpy
import numpy as np
from mathutils import Vector

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_3D_DIR = os.path.dirname(SCRIPTS_DIR)
NPR_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")  # studio: vendored blender-skills (was ~/.agents/skills/...)

for p in (SCRIPTS_DIR, NPR_SCRIPTS):
    if p not in sys.path:
        sys.path.insert(0, p)

import assemble_and_rig as base_rig
import generic_idle_anim as generic_anim
import texture_refine
import toon_setup

ASSET_DIR = base_rig.ASSET_DIR
ASSET_NAME = base_rig.ASSET_NAME
BODY_OBJ_NAME = os.environ.get("ART3D_BODY_OBJ", "Mage_Body")
WEAPON_OBJ_NAME = os.environ.get("ART3D_WEAPON_OBJ", "Mage_Staff")
BODY_GLB = os.path.join(ASSET_DIR, "raw", "mage_body_raw.glb")
STAFF_GLB = os.path.join(ASSET_DIR, "raw", "mage_staff_raw.glb")
BLEND_OUT = os.path.join(ASSET_DIR, "outputs", f"{ASSET_NAME}_npr_rigged.blend")
GLB_OUT = os.path.join(ASSET_DIR, "outputs", f"{ASSET_NAME}_npr_rigged.glb")
RENDER_DIR = os.path.join(ASSET_DIR, "renders")
CONCEPT_PATH = os.path.join(ASSET_DIR, "concept", "concept_original.png")
# ART3D_GRADE=witch: keep sapphire-blue gems blue and leave light lavender hair untouched.
GRADE_PROFILE = os.environ.get("ART3D_GRADE", "chibi")
KEEP_BLUE_GEMS = GRADE_PROFILE == "witch"
PROTECT_LIGHT_HAIR = GRADE_PROFILE == "witch"
BRIGHT_GOLD = GRADE_PROFILE == "witch"  # concept uses bright yellow gold + mid violet, not antique brass


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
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
    out = np.empty((len(h), 3), dtype=np.float32)
    for k, vals in enumerate(((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))):
        m = i == k
        out[m] = np.stack([vals[0][m], vals[1][m], vals[2][m]], 1)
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


def grade_albedo_textures(body_ob: bpy.types.Object, staff_ob: bpy.types.Object):
    """HSV-selective Albedo grading preserving clean skin & silver hair."""
    if GRADE_PROFILE == "archer":
        # Elf archer: bright golden hair + gold trims, forest-green cloth; no hue shifts, skin protected.
        for ob, tag in ((staff_ob, "BOW"), (body_ob, "BODY")):
            im = _find_base_color_image(ob)
            w, hh = im.size
            pix = np.empty(w * hh * 4, dtype=np.float32)
            im.pixels.foreach_get(pix)
            arr = pix.reshape(-1, 4)
            h, s, v = _rgb_to_hsv(arr[:, :3])
            skin = (((h < 0.095) | (h > 0.95)) & (s > 0.08) & (s < 0.48) & (v > 0.52)).astype(np.float32)
            non_skin = 1.0 - skin
            w_gold = np.where((h >= 0.10) & (h <= 0.19), np.clip((s - 0.25) / 0.15, 0.0, 1.0), 0.0) * non_skin
            w_green = np.where((h >= 0.20) & (h <= 0.45), np.clip((s - 0.15) / 0.15, 0.0, 1.0), 0.0)
            s_new = np.clip(s * (1.0 + 0.15 * w_gold + 0.12 * w_green), 0.0, 1.0)
            v_gold = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.90) * 1.06, 0.0, 1.0)
            v_new = np.clip(v * (1.0 - w_gold) + v_gold * w_gold, 0.0, 1.0)
            arr[:, :3] = _hsv_to_rgb(h, s_new, v_new)
            im.pixels.foreach_set(arr.ravel())
            im.update()
            print(f"GRADED_ARCHER_{tag}_ALBEDO gold_px={int((w_gold > 0.1).sum())} green_px={int((w_green > 0.1).sum())}", flush=True)
        return
    if GRADE_PROFILE == "knight":
        staff_im = _find_base_color_image(staff_ob)
        sw, sh = staff_im.size
        spix = np.empty(sw * sh * 4, dtype=np.float32)
        staff_im.pixels.foreach_get(spix)
        sarr = spix.reshape(-1, 4)
        h, s, v = _rgb_to_hsv(sarr[:, :3])

        w_gold = np.where((h >= 0.08) & (h <= 0.20), np.clip((s - 0.22) / 0.14, 0.0, 1.0), 0.0)
        s_new = np.clip(s * (1.0 + 0.18 * w_gold), 0.0, 1.0)
        v_gold = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.88) * 1.08, 0.0, 1.0)
        v_new = np.clip(v * (1.0 - w_gold) + v_gold * w_gold, 0.0, 1.0)
        sarr[:, :3] = _hsv_to_rgb(h, s_new, v_new)
        staff_im.pixels.foreach_set(sarr.ravel())
        staff_im.update()
        print(f"GRADED_KNIGHT_SWORD_ALBEDO gold_px={int((w_gold > 0.1).sum())}", flush=True)

        body_im = _find_base_color_image(body_ob)
        bw, bh = body_im.size
        bpix = np.empty(bw * bh * 4, dtype=np.float32)
        body_im.pixels.foreach_get(bpix)
        barr = bpix.reshape(-1, 4)
        h, s, v = _rgb_to_hsv(barr[:, :3])

        skin_mask = (((h < 0.095) | (h > 0.95)) & (s > 0.08) & (s < 0.48) & (v > 0.52)).astype(np.float32)
        non_skin = 1.0 - skin_mask
        w_gold = np.where((h >= 0.085) & (h <= 0.19), np.clip((s - 0.24) / 0.14, 0.0, 1.0), 0.0) * non_skin
        w_red = np.where(((h < 0.055) | (h > 0.92)) & (s > 0.35), 1.0, 0.0) * non_skin

        s_new = np.clip(s * (1.0 + 0.15 * w_gold + 0.22 * w_red), 0.0, 1.0)
        v_gold = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.90) * 1.06, 0.0, 1.0)
        v_red = np.power(np.clip(v, 1e-5, 1.0), 0.98) * 0.98
        w_sum = np.clip(w_gold + w_red, 0.0, 1.0)
        v_new = np.clip(v * (1.0 - w_sum) + v_gold * w_gold + v_red * w_red, 0.0, 1.0)

        barr[:, :3] = _hsv_to_rgb(h, s_new, v_new)
        body_im.pixels.foreach_set(barr.ravel())
        body_im.update()
        print(
            f"GRADED_KNIGHT_BODY_ALBEDO gold_px={int((w_gold > 0.1).sum())} "
            f"red_px={int((w_red > 0.1).sum())} skin_protected_px={int(skin_mask.sum())}",
            flush=True,
        )
        return

    staff_im = _find_base_color_image(staff_ob)
    sw, sh = staff_im.size
    spix = np.empty(sw * sh * 4, dtype=np.float32)
    staff_im.pixels.foreach_get(spix)
    sarr = spix.reshape(-1, 4)
    h, s, v = _rgb_to_hsv(sarr[:, :3])

    w_blue = np.where((h >= 0.50) & (h <= 0.74), np.clip((s - 0.16) / 0.18, 0.0, 1.0), 0.0)
    if KEEP_BLUE_GEMS:
        w_blue = np.zeros_like(w_blue)
    w_gold = np.where((h >= 0.08) & (h <= 0.20), np.clip((s - 0.20) / 0.15, 0.0, 1.0), 0.0)

    h_new = (h * (1.0 - w_blue) + 0.785 * w_blue - 0.014 * w_gold) % 1.0
    s_new = np.clip(s * (1.0 + 0.32 * w_blue + 0.12 * w_gold), 0.0, 1.0)
    v_blue = np.power(np.clip(v, 1e-5, 1.0), 1.15)
    v_gold = np.power(np.clip(v, 1e-5, 1.0), 1.18) * 0.86
    if BRIGHT_GOLD:
        s_new = np.clip(s * (1.0 + 0.30 * w_gold), 0.0, 1.0)
        v_gold = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.80) * 1.15, 0.0, 1.0)
    v_new = np.clip(v * (1.0 - w_blue - w_gold) + v_blue * w_blue + v_gold * w_gold, 0.0, 1.0)

    sarr[:, :3] = _hsv_to_rgb(h_new, s_new, v_new)
    staff_im.pixels.foreach_set(sarr.ravel())
    staff_im.update()
    print(f"GRADED_STAFF_ALBEDO blue_px={int((w_blue > 0.1).sum())} gold_px={int((w_gold > 0.1).sum())}", flush=True)

    body_im = _find_base_color_image(body_ob)
    bw, bh = body_im.size
    bpix = np.empty(bw * bh * 4, dtype=np.float32)
    body_im.pixels.foreach_get(bpix)
    barr = bpix.reshape(-1, 4)
    h, s, v = _rgb_to_hsv(barr[:, :3])

    skin_mask = (((h < 0.095) | (h > 0.95)) & (s > 0.08) & (s < 0.48) & (v > 0.52)).astype(np.float32)
    non_skin = 1.0 - skin_mask

    w_purp = np.where((h >= 0.68) & (h <= 0.90), np.clip((s - 0.18) / 0.16, 0.0, 1.0), 0.0) * non_skin
    if PROTECT_LIGHT_HAIR:
        w_purp = w_purp * (1.0 - np.clip((v - 0.50) / 0.15, 0.0, 1.0))
    w_gold = np.where((h >= 0.085) & (h <= 0.19), np.clip((s - 0.24) / 0.14, 0.0, 1.0), 0.0) * non_skin
    w_red = np.where(((h < 0.055) | (h > 0.92)) & (s > 0.35), 1.0, 0.0) * non_skin
    w_parch = (1.0 - np.clip(s / 0.18, 0.0, 1.0)) * non_skin * np.clip((v - 0.80) / 0.15, 0.0, 1.0)

    h_new = (h - 0.012 * w_gold) % 1.0
    h_new = h_new * (1.0 - 0.35 * w_purp) + 0.755 * (0.35 * w_purp)
    s_new = np.clip(s * (1.0 + 0.26 * w_purp + 0.18 * w_gold + 0.28 * w_red), 0.0, 1.0)

    v_purp = np.power(np.clip(v, 1e-5, 1.0), 1.06) * 0.92
    v_gold = np.power(np.clip(v, 1e-5, 1.0), 1.12) * 0.88
    if BRIGHT_GOLD:
        v_purp = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.78) * 1.10, 0.0, 1.0)
        v_gold = np.clip(np.power(np.clip(v, 1e-5, 1.0), 0.85) * 1.12, 0.0, 1.0)
    v_red = np.power(np.clip(v, 1e-5, 1.0), 0.98) * 0.98
    v_parch = np.minimum(v, 0.94) * 0.97

    w_sum = np.clip(w_purp + w_gold + w_red + w_parch, 0.0, 1.0)
    v_new = v * (1.0 - w_sum) + v_purp * w_purp + v_gold * w_gold + v_red * w_red + v_parch * w_parch
    s_new = np.clip(s_new + 0.04 * w_parch, 0.0, 1.0)
    h_new = np.where(w_parch > 0.2, h_new * (1.0 - 0.4 * w_parch) + 0.105 * (0.4 * w_parch), h_new)

    barr[:, :3] = _hsv_to_rgb(h_new, s_new, np.clip(v_new, 0.0, 1.0))
    body_im.pixels.foreach_set(barr.ravel())
    body_im.update()
    print(
        f"GRADED_BODY_ALBEDO purp_px={int((w_purp > 0.1).sum())} gold_px={int((w_gold > 0.1).sum())} "
        f"red_px={int((w_red > 0.1).sum())} skin_protected_px={int(skin_mask.sum())}",
        flush=True,
    )


def _median_cut_quantize(rgb_uint8: np.ndarray, mask_opaque: np.ndarray, n_colors: int = 48) -> np.ndarray:
    pts = rgb_uint8[mask_opaque].astype(np.float32)
    if len(pts) == 0:
        return rgb_uint8
    buckets = [pts]
    while len(buckets) < n_colors:
        best_idx = max(range(len(buckets)), key=lambda i: float((buckets[i].max(0) - buckets[i].min(0)).max()) if len(buckets[i]) > 1 else -1.0)
        b = buckets[best_idx]
        if len(b) <= 1:
            break
        ch = int(np.argmax(b.max(0) - b.min(0)))
        b = b[np.argsort(b[:, ch])]
        mid = len(b) // 2
        buckets[best_idx:best_idx + 1] = [b[:mid], b[mid:]]
    palette = np.array([b.mean(axis=0) for b in buckets], dtype=np.float32)
    out = rgb_uint8.copy()
    fg = rgb_uint8[mask_opaque].astype(np.float32)
    nearest = np.argmin(((fg[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2), axis=1)
    out[mask_opaque] = np.clip(np.round(palette[nearest]), 0, 255).astype(np.uint8)
    return out


def make_pixel_preview(alpha_png_path: str, out_path: str, grid_size: int = 96, out_size: int = 768):
    arr = base_rig._load_rgba_top_down(alpha_png_path)
    fg = arr[:, :, 3] > 0.35
    ys, xs = np.where(fg)
    y0, y1 = max(0, int(ys.min()) - 8), min(arr.shape[0], int(ys.max()) + 9)
    x0, x1 = max(0, int(xs.min()) - 8), min(arr.shape[1], int(xs.max()) + 9)
    crop = arr[y0:y1, x0:x1, :]
    ch, cw = crop.shape[0], crop.shape[1]
    side = max(ch, cw)
    sq = np.zeros((side, side, 4), dtype=np.float32)
    sq[(side - ch) // 2:(side - ch) // 2 + ch, (side - cw) // 2:(side - cw) // 2 + cw, :] = crop

    target = grid_size - 4
    premult = sq.copy()
    premult[:, :, :3] *= premult[:, :, 3:4]
    small = np.zeros((grid_size, grid_size, 4), dtype=np.float32)
    for iy in range(target):
        sy0, sy1 = int(iy * side / target), max(int(iy * side / target) + 1, int((iy + 1) * side / target))
        for ix in range(target):
            sx0, sx1 = int(ix * side / target), max(int(ix * side / target) + 1, int((ix + 1) * side / target))
            block = premult[sy0:sy1, sx0:sx1, :]
            a_mean = float(block[:, :, 3].mean())
            rgb_mean = block[:, :, :3].sum(axis=(0, 1)) / max(1e-5, float(block[:, :, 3].sum())) if a_mean > 0.02 else np.zeros(3, dtype=np.float32)
            small[iy + 2, ix + 2, :3] = np.clip(rgb_mean, 0.0, 1.0)
            small[iy + 2, ix + 2, 3] = a_mean

    opaque = small[:, :, 3] >= 0.45
    rgb_q = _median_cut_quantize(np.clip(np.round(small[:, :, :3] * 255.0), 0, 255).astype(np.uint8), opaque, n_colors=48)

    padded = np.pad(opaque, 1, mode="constant", constant_values=False)
    neighbor = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    outline_px = neighbor & (~opaque)
    rgb_q[outline_px] = np.array([27, 17, 36], dtype=np.uint8)
    final_fg = opaque | outline_px

    bg = np.ones((grid_size, grid_size, 4), dtype=np.float32)
    bg[:, :, :3] = np.array([0.84, 0.84, 0.875], dtype=np.float32)
    yy, xx = np.mgrid[0:grid_size, 0:grid_size]
    fy = np.where(final_fg)[0].max() if final_fg.any() else grid_size - 8
    ell = (((xx - grid_size * 0.5) / (grid_size * 0.34)) ** 2 + ((yy - (fy - 2.0)) / (grid_size * 0.08)) ** 2) <= 1.0
    bg[ell, :3] = 0.96
    bg[final_fg, :3] = rgb_q.astype(np.float32)[final_fg] / 255.0
    bg[:, :, 3] = 1.0

    base_rig._save_top_down_png(base_rig._resize_nn(bg, out_size), out_path)
    print(f"PIXEL_PREVIEW_SAVED path={out_path}", flush=True)


def render_npr_suite(arm_obj, body_ob, staff_ob):
    os.makedirs(RENDER_DIR, exist_ok=True)
    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE"
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    sc.eevee.taa_render_samples = 32
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"

    cam_d = bpy.data.cameras.new("Render_Cam")
    cam_d.lens = 55.0
    cam = bpy.data.objects.new("Render_Cam", cam_d)
    sc.collection.objects.link(cam)
    sc.camera = cam

    def aim_cam(dvec: Vector, center: Vector, dist: float, res: int, out_path: str):
        d = dvec.normalized()
        cam.location = center + d * dist
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        r.resolution_x = res
        r.resolution_y = res
        r.resolution_percentage = 100
        r.filepath = out_path
        bpy.ops.render.render(write_still=True)

    saved_action = arm_obj.animation_data.action if arm_obj.animation_data else None
    if arm_obj.animation_data:
        arm_obj.animation_data.action = None

    base_rig.set_pose_world_targets(arm_obj, {})
    center_rest = Vector((0.0, 0.0, base_rig.BODY_H * 0.53))
    rest_paths = {}
    for vn, dv in (
        ("front", Vector((0.0, -1.0, 0.06))),
        ("three_quarter", Vector((0.70, -0.70, 0.22))),
        ("side_left", Vector((-1.0, 0.0, 0.05))),
        ("back", Vector((0.0, 1.0, 0.08))),
    ):
        op = os.path.join(RENDER_DIR, f"rest_{vn}.png")
        aim_cam(dv, center_rest, 3.05, 768, op)
        rest_paths[vn] = op

    cell = 768
    sheet = np.ones((cell * 2, cell * 2, 4), dtype=np.float32)
    for idx, k in enumerate(("front", "three_quarter", "side_left", "back")):
        rr, cc = idx // 2, idx % 2
        sheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = base_rig._resize_nn(
            base_rig._load_rgba_top_down(rest_paths[k]), cell
        )
    base_rig._save_top_down_png(sheet, os.path.join(RENDER_DIR, "contact_sheet_rest.png"))

    # Detail close-ups (1: cloak hem meander / chest & head, 2: low-angle hat brim / back cape, 3: weapon)
    det_hem_p = os.path.join(RENDER_DIR, "_det_hem.png")
    det_brim_p = os.path.join(RENDER_DIR, "_det_brim.png")
    det_staff_p = os.path.join(RENDER_DIR, "_det_staff.png")
    if GRADE_PROFILE == "knight":
        aim_cam(Vector((0.18, -0.98, 0.06)), Vector((0.0, -0.02, base_rig.BODY_H * 0.66)), 1.15, cell, det_hem_p)
        aim_cam(Vector((-0.38, 0.92, 0.04)), Vector((0.0, 0.02, base_rig.BODY_H * 0.36)), 1.45, cell, det_brim_p)
        aim_map, align_ref = generic_anim.get_ready_arm_aims(weapon_side="L", weapon_style=base_rig.WEAPON_STYLE)
        hero_dirs = {
            "Spine": Vector((0.02, 0.0, 1.0)),
            "Chest": Vector((0.02, 0.0, 1.0)),
            "Head": Vector((-0.02, -0.03, 1.0)),
            "UpperArm.L": aim_map["upper_arm.L"],
            "LowerArm.L": aim_map["lower_arm.L"],
            "Hand.L": aim_map["hand.L"],
            "Weapon_Socket.L": aim_map["weapon_socket.L"],
            "UpperArm.R": aim_map["upper_arm.R"],
            "LowerArm.R": aim_map["lower_arm.R"],
            "Hand.R": aim_map["hand.R"],
        }
    else:
        aim_cam(Vector((-0.55, 0.80, -0.05)), Vector((0.0, 0.02, 0.22)), 1.25, cell, det_hem_p)
        aim_cam(Vector((0.35, -0.92, -0.35)), Vector((0.0, -0.02, base_rig.BODY_H * 0.72)), 1.35, cell, det_brim_p)
        align_ref = (1.0, 0.0, 0.0)
        hero_dirs = {
            "Spine": Vector((0.03, 0.0, 1.0)),
            "Chest": Vector((0.03, 0.0, 1.0)),
            "Head": Vector((-0.03, -0.04, 1.0)),
            "UpperArm.L": Vector((0.50, -0.40, -0.76)),
            "LowerArm.L": Vector((0.28, -0.82, 0.48)),
            "Hand.L": Vector((0.15, -0.95, 0.15)),
            "Weapon_Socket.L": Vector((0.28, 0.02, 0.96)),
            "UpperArm.R": Vector((-0.78, -0.22, -0.58)),
            "LowerArm.R": Vector((-0.72, -0.58, 0.35)),
            "Hand.R": Vector((-0.65, -0.72, 0.22)),
        }
    base_rig.set_pose_world_targets(arm_obj, hero_dirs)

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="POSE")
    ws_pb = arm_obj.pose.bones["Weapon_Socket.L"]
    generic_anim.align_weapon_socket_forward(arm_obj, ws_pb, ref_axis=align_ref)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()

    hero_front_p = os.path.join(RENDER_DIR, "hero_npr_front.png")
    hero_34_p = os.path.join(RENDER_DIR, "hero_npr_34.png")
    hero_alpha_p = os.path.join(RENDER_DIR, "hero_npr_alpha.png")
    hero_pixel_p = os.path.join(RENDER_DIR, "hero_pixel_preview.png")

    if GRADE_PROFILE == "knight":
        hero_center = Vector((0.0, 0.22, center_rest.z + 0.06))
        hero_dist = 3.85
        hero_34_dir = Vector((-0.76, -0.64, 0.14))
        aim_cam(Vector((0.0, -1.0, 0.06)), hero_center, hero_dist, 1024, hero_front_p)
        aim_cam(hero_34_dir, hero_center, hero_dist, 768, hero_34_p)
        hv_paths = []
        for vn, dv in (
            ("front", Vector((0.0, -1.0, 0.06))),
            ("34_right", hero_34_dir),
            ("side_left", Vector((-1.0, 0.0, 0.08))),
            ("back", Vector((0.0, 1.0, 0.08))),
        ):
            hp = os.path.join(RENDER_DIR, f"_hv_{vn}.png")
            aim_cam(dv, hero_center, hero_dist, cell, hp)
            hv_paths.append(hp)
        hv_sheet = np.ones((cell * 2, cell * 2, 4), dtype=np.float32)
        for idx, hp in enumerate(hv_paths):
            rr, cc = idx // 2, idx % 2
            hv_sheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = base_rig._resize_nn(
                base_rig._load_rgba_top_down(hp), cell
            )
            try:
                os.remove(hp)
            except OSError:
                pass
        base_rig._save_top_down_png(hv_sheet, os.path.join(RENDER_DIR, "hero_4view_check.png"))
    else:
        hero_center = Vector((0.05, 0.0, center_rest.z))
        hero_dist = 3.05
        hero_34_dir = Vector((0.68, -0.72, 0.22))
        aim_cam(Vector((0.0, -1.0, 0.06)), hero_center, hero_dist, 1024, hero_front_p)
        aim_cam(hero_34_dir, hero_center, hero_dist, 768, hero_34_p)

    # Detail close-up 3: weapon head/crossguard in hero pose
    sz = [vt.co.z for vt in staff_ob.data.vertices]
    frac = 0.25 if GRADE_PROFILE == "knight" else 0.74
    staff_head_z = min(sz) + frac * (max(sz) - min(sz))
    staff_head_w = staff_ob.matrix_world @ Vector((0.0, 0.0, staff_head_z))
    det_w_dir = Vector((0.86, -0.50, 0.14)) if GRADE_PROFILE == "knight" else Vector((0.25, -0.95, 0.10))
    aim_cam(det_w_dir, staff_head_w, 1.35 if GRADE_PROFILE == "knight" else 1.05, cell, det_staff_p)
    det_panels = [base_rig._load_rgba_top_down(p) for p in (det_hem_p, det_brim_p, det_staff_p)]
    det_sep = 8
    det_comp = np.ones((cell, cell * 3 + det_sep * 2, 4), dtype=np.float32)
    xc = 0
    for idx, dp in enumerate(det_panels):
        det_comp[:, xc:xc + cell, :] = dp
        xc += cell
        if idx < 2:
            det_comp[:, xc:xc + det_sep, :3] = 0.65
            xc += det_sep
    base_rig._save_top_down_png(det_comp, os.path.join(RENDER_DIR, "detail_check.png"))
    for p in (det_hem_p, det_brim_p, det_staff_p):
        try:
            os.remove(p)
        except OSError:
            pass

    floor_ob = bpy.data.objects.get("Studio_GroundShadow")
    if floor_ob:
        floor_ob.hide_render = True
    r.film_transparent = True
    alpha_dir = hero_34_dir if GRADE_PROFILE == "knight" else Vector((0.0, -1.0, 0.06))
    aim_cam(alpha_dir, hero_center, hero_dist, 1024, hero_alpha_p)
    r.film_transparent = False
    if floor_ob:
        floor_ob.hide_render = False

    make_pixel_preview(hero_alpha_p, hero_pixel_p, grid_size=96, out_size=cell)

    if os.path.exists(CONCEPT_PATH):
        c_arr = base_rig._load_rgba_top_down(CONCEPT_PATH)
        mask = (c_arr[:, :, 3] > 0.1) & ~((c_arr[:, :, 0] > 0.96) & (c_arr[:, :, 1] > 0.96) & (c_arr[:, :, 2] > 0.96))
        ys, xs = np.where(mask)
        y0, y1 = max(0, int(ys.min()) - 24), min(c_arr.shape[0], int(ys.max()) + 24)
        x0, x1 = max(0, int(xs.min()) - 24), min(c_arr.shape[1], int(xs.max()) + 24)
        crop = c_arr[y0:y1, x0:x1, :]
        ch, cw = crop.shape[0], crop.shape[1]
        side = max(ch, cw)
        sq = np.ones((side, side, 4), dtype=np.float32)
        sq[(side - ch) // 2:(side - ch) // 2 + ch, (side - cw) // 2:(side - cw) // 2 + cw, :] = crop
        panels = [base_rig._resize_nn(sq, cell)]
        compare_hero = hero_34_p if GRADE_PROFILE == "knight" else hero_front_p
        for p in (compare_hero, hero_pixel_p):
            if os.path.exists(p):
                panels.append(base_rig._resize_nn(base_rig._load_rgba_top_down(p), cell))

        sep = 8
        total_w = cell * len(panels) + sep * (len(panels) - 1)
        comp = np.ones((cell, total_w, 4), dtype=np.float32)
        x_cur = 0
        for idx, pnl in enumerate(panels):
            comp[:, x_cur:x_cur + cell, :] = pnl
            x_cur += cell
            if idx < len(panels) - 1:
                comp[:, x_cur:x_cur + sep, :3] = 0.65
                x_cur += sep
        base_rig._save_top_down_png(comp, os.path.join(RENDER_DIR, "compare_local.png"))

    base_rig.set_pose_world_targets(arm_obj, {})
    if arm_obj.animation_data and saved_action is not None:
        arm_obj.animation_data.action = saved_action

    # Render generic Idle_Ready 8-frame strip + optional GIF frames
    gif_dir = os.environ.get("ART3D_GIF_DIR") or None
    idle_dvec = (-0.76, -0.64, 0.14) if GRADE_PROFILE == "knight" else (0.36, -0.93, 0.14)
    generic_anim.render_idle_preview(
        arm_obj, body_ob, RENDER_DIR, action_name="Idle_Ready",
        gif_frames_dir=gif_dir, gif_count=20, center_z=center_rest.z,
        cam_dist=3.75 if GRADE_PROFILE == "knight" else 3.05,
        cam_dvec=idle_dvec,
    )
    if GRADE_PROFILE == "knight" and "Attack_Slash" in bpy.data.actions:
        atk_gif_dir = os.environ.get("ART3D_ATTACK_GIF_DIR") or None
        generic_anim.render_attack_preview(
            arm_obj, body_ob, staff_ob, RENDER_DIR, action_name="Attack_Slash",
            cycle_frames=48, center_z=center_rest.z, cam_dist=4.60,
            cam_dvec=(-0.72, -0.68, 0.16), gif_frames_dir=atk_gif_dir, gif_count=24,
        )


def main():
    os.makedirs(os.path.dirname(BLEND_OUT), exist_ok=True)
    os.makedirs(RENDER_DIR, exist_ok=True)
    base_rig.reset_scene()
    col_char = base_rig.ensure_collection("COL_Character")
    col_rig = base_rig.ensure_collection("COL_Rig")
    col_studio = base_rig.ensure_collection("COL_Studio")

    body_ob = base_rig._import_single_mesh(BODY_GLB, BODY_OBJ_NAME, col_char)
    base_rig.normalize_body(body_ob, target_h=base_rig.BODY_H)

    staff_ob = base_rig._import_single_mesh(STAFF_GLB, WEAPON_OBJ_NAME, col_char)
    base_rig.normalize_and_straighten_staff(staff_ob, target_h=base_rig.STAFF_H)

    arm_obj, _ = base_rig.build_and_rig_humanoid(body_ob, staff_ob, col_rig)
    base_rig.create_animations(arm_obj)

    grade_albedo_textures(body_ob, staff_ob)
    if GRADE_PROFILE == "witch":
        texture_refine.refine_purple_witch_body(body_ob)
        texture_refine.refine_purple_witch_staff(staff_ob)
    bpy.ops.file.pack_all()

    n_body = toon_setup.smooth_outline_normals(body_ob)
    n_staff = toon_setup.smooth_outline_normals(staff_ob)
    print(f"OUTLINE_NORMALS_BAKED body_min_z={n_body:.3f} staff_min_z={n_staff:.3f}", flush=True)

    bpy.ops.object.select_all(action="DESELECT")
    for o in (arm_obj, body_ob, staff_ob):
        o.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.export_scene.gltf(
        filepath=GLB_OUT,
        export_format="GLB",
        use_selection=True,
        export_apply=False,
        export_materials="EXPORT",
        export_skins=True,
        export_animations=True,
        export_nla_strips=True,
        export_yup=True,
    )
    print(f"ENGINE_GLB_EXPORTED path={GLB_OUT}", flush=True)

    base_rig.setup_dark_fantasy_studio(col_studio)
    if GRADE_PROFILE in ("knight", "archer"):
        shadow_tint = (0.50, 0.54, 0.70)
        outline_color = (0.07, 0.07, 0.11)
    else:
        shadow_tint = (0.58, 0.46, 0.74)
        outline_color = (0.09, 0.05, 0.13)
    toon_res = toon_setup.run(
        objects=[BODY_OBJ_NAME, WEAPON_OBJ_NAME],
        bands=3,
        shadow_tint=shadow_tint,
        threshold=-0.16,
        softness=0.04,
        rim=0.18,
        spec=0.0,
        lighting="key",
        light="Sun_Key",
        outline=0.0060,
        outline_color=outline_color,
        smooth_normals=False,
    )
    print("TOON_SETUP_RES:", toon_res, flush=True)

    staff_mod = staff_ob.modifiers.get("NPR_Outline")
    if staff_mod:
        staff_mod.thickness = 0.0040

    mod_names = [m.name for m in body_ob.modifiers]
    if "Armature" in mod_names and "NPR_Outline" in mod_names and mod_names.index("NPR_Outline") < mod_names.index("Armature"):
        bpy.ops.object.select_all(action="DESELECT")
        body_ob.select_set(True)
        bpy.context.view_layer.objects.active = body_ob
        bpy.ops.object.modifier_move_to_index(modifier="NPR_Outline", index=len(mod_names) - 1)

    render_npr_suite(arm_obj, body_ob, staff_ob)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=BLEND_OUT)
    print(f"NPR_STYLE_OK blend={BLEND_OUT} glb={GLB_OUT}", flush=True)


if __name__ == "__main__":
    main()
