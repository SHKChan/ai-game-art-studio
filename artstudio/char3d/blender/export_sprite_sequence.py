# -*- coding: utf-8 -*-
"""V2 Multi-Pass Orthographic Sprite Exporter (read-only on source .blend).

Outputs 4 pixel-aligned 512x512 passes per frame into <tmp-dir>:
  1. raw_cel_XX.png    : High-contrast concept-toned cel color (8-bit RGBA, zero Solidify hull bleed)
  2. raw_depth_XX.png  : Exact linear View-Z-Depth (16-bit RGBA, Raw)
  3. raw_normal_XX.png : Exact world surface normals packed 0.5*N + 0.5 (16-bit RGBA, Raw)
  4. raw_albedo_XX.png : Unlit flat painted BaseColor boundaries (8-bit RGBA, Standard)
"""

import argparse
import json
import os
import sys
import bpy
from mathutils import Vector

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import generic_idle_anim as generic_anim


def _lin(c):
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c[:3]) + (1.0,)


def _configure_toon_for_concept(
    mesh_obs: list[bpy.types.Object],
    shadow_tint: tuple[float, float, float] = (0.42, 0.30, 0.62),
):
    """Tune NPR_toon sockets in-memory for crisp concept-art contrast & weapon metallic glints."""
    for ob in mesh_obs:
        is_staff = any(k in ob.name.lower() for k in ("staff", "weapon", "sword", "bow"))
        for slot in ob.material_slots:
            mat = slot.material
            if not (mat and mat.use_nodes and mat.node_tree):
                continue
            nd = mat.node_tree.nodes.get("NPR_toon")
            if nd is None:
                continue
            if "Shadow Tint" in nd.inputs:
                nd.inputs["Shadow Tint"].default_value = _lin(shadow_tint)
            if "Threshold" in nd.inputs:
                nd.inputs["Threshold"].default_value = -0.10
            if "Softness" in nd.inputs:
                nd.inputs["Softness"].default_value = 0.015
            if "Rim" in nd.inputs:
                nd.inputs["Rim"].default_value = 0.26
            if "Specular" in nd.inputs:
                nd.inputs["Specular"].default_value = 0.38 if is_staff else 0.0


def _build_linear_depth_mat(z_min: float, z_max: float) -> bpy.types.Material:
    mat = bpy.data.materials.get("Tmp_LinearDepth") or bpy.data.materials.new("Tmp_LinearDepth")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    cam_d = nt.nodes.new("ShaderNodeCameraData")
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = z_min
    mr.inputs["From Max"].default_value = z_max
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = 1.0
    em = nt.nodes.new("ShaderNodeEmission")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(cam_d.outputs["View Z Depth"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _build_world_normal_mat() -> bpy.types.Material:
    mat = bpy.data.materials.get("Tmp_WorldNormal") or bpy.data.materials.new("Tmp_WorldNormal")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    vm = nt.nodes.new("ShaderNodeVectorMath")
    vm.operation = "MULTIPLY_ADD"
    vm.inputs[1].default_value = (0.5, 0.5, 0.5)
    vm.inputs[2].default_value = (0.5, 0.5, 0.5)
    em = nt.nodes.new("ShaderNodeEmission")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(geo.outputs["Normal"], vm.inputs[0])
    nt.links.new(vm.outputs["Vector"], em.inputs["Color"])
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat


def _switch_to_flat_albedo(mesh_obs: list[bpy.types.Object]) -> list[tuple]:
    """Temporarily wire Base Color straight to Emission for unlit material-boundary pass."""
    saved = []
    seen = set()
    for ob in mesh_obs:
        for slot in ob.material_slots:
            mat = slot.material
            if not (mat and mat.use_nodes and mat.node_tree) or mat.name in seen or mat.name == "NPR_M_Outline":
                continue
            seen.add(mat.name)
            nt = mat.node_tree
            out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
            if out is None:
                continue
            surf = out.inputs["Surface"]
            orig_from = surf.links[0].from_socket if surf.is_linked else None
            nd_toon = nt.nodes.get("NPR_toon")
            nd_bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

            bc_sock = None
            bc_val = (0.8, 0.8, 0.8, 1.0)
            if nd_toon and "Base Color" in nd_toon.inputs:
                bc = nd_toon.inputs["Base Color"]
                if bc.is_linked:
                    bc_sock = bc.links[0].from_socket
                else:
                    bc_val = tuple(bc.default_value)
            elif nd_bsdf and "Base Color" in nd_bsdf.inputs:
                bc = nd_bsdf.inputs["Base Color"]
                if bc.is_linked:
                    bc_sock = bc.links[0].from_socket
                else:
                    bc_val = tuple(bc.default_value)

            em = nt.nodes.new("ShaderNodeEmission")
            em.name = "Tmp_FlatAlbedo"
            if bc_sock is not None:
                nt.links.new(bc_sock, em.inputs["Color"])
            else:
                em.inputs["Color"].default_value = bc_val
            nt.links.new(em.outputs[0], surf)
            saved.append((nt, out, orig_from, em))
    return saved


def _restore_from_flat_albedo(saved: list[tuple]):
    for nt, out, orig_from, em in saved:
        if orig_from is not None:
            nt.links.new(orig_from, out.inputs["Surface"])
        nt.nodes.remove(em)


DIR_VECTORS = {
    "down": Vector((0.0, -0.984, 0.18)),
    "left": Vector((0.984, 0.0, 0.18)),
    "right": Vector((-0.984, 0.0, 0.18)),
    "up": Vector((0.0, 0.984, 0.18)),
}


def _compute_multi_dir_framing(
    cam: bpy.types.Object,
    mesh_obs: list[bpy.types.Object],
    sample_frames: list[int],
    dir_items: list[tuple[str, Vector]],
    cam_dist: float = 3.20,
    margin_frac: float = 0.042,
    target_ortho: float | None = None,
):
    """Compute ONE shared ortho_scale & ground-line vertical center across all directions & frames."""
    sc = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    init_center = Vector((0.0, 0.0, 0.62))

    per_dir_uv = {}
    all_u_spans, all_v_min, all_v_max, all_z = [], [], [], []
    foot_zs, staff_bot_zs = [], []

    for dir_name, cam_dir in dir_items:
        d = cam_dir.normalized()
        cam.location = init_center + d * cam_dist
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        inv_cam = cam.matrix_world.inverted()

        u_vals, v_vals = [], []
        for f in sample_frames:
            sc.frame_set(f)
            bpy.context.view_layer.update()
            for ob in mesh_obs:
                ev = ob.evaluated_get(depsgraph)
                me = ev.to_mesh()
                mat_w = ev.matrix_world
                is_body = "body" in ob.name.lower()
                is_staff = any(k in ob.name.lower() for k in ("staff", "weapon", "sword"))
                z_list = []
                for vt in me.vertices:
                    wco = mat_w @ vt.co
                    cco = inv_cam @ wco
                    u_vals.append(cco.x)
                    v_vals.append(cco.y)
                    all_z.append(-cco.z)
                    if is_body or is_staff:
                        z_list.append(wco.z)
                ev.to_mesh_clear()
                if z_list:
                    if is_body:
                        foot_zs.append(min(z_list))
                    if is_staff:
                        staff_bot_zs.append(min(z_list))

        u_min, u_max = min(u_vals), max(u_vals)
        v_min, v_max = min(v_vals), max(v_vals)
        per_dir_uv[dir_name] = (0.5 * (u_min + u_max), d)
        all_u_spans.append(u_max - u_min)
        all_v_min.append(v_min)
        all_v_max.append(v_max)

    v_lo, v_hi = min(all_v_min), max(all_v_max)
    v_mid = 0.5 * (v_lo + v_hi)
    span = max(max(all_u_spans), v_hi - v_lo) + 0.012
    auto_ortho = span / max(0.5, 1.0 - 2.0 * margin_frac)
    if target_ortho is not None and target_ortho > auto_ortho:
        ortho_scale = float(target_ortho)
        v_mid = float(v_lo + (0.5 - margin_frac) * ortho_scale)
    else:
        ortho_scale = auto_ortho

    cam_poses = {}
    for dir_name, (u_mid, d) in per_dir_uv.items():
        cam.location = init_center + d * cam_dist
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        cam_mat = cam.matrix_world.to_3x3()
        loc = cam.location + cam_mat.col[0].xyz * u_mid + cam_mat.col[1].xyz * v_mid
        cam_poses[dir_name] = (loc.copy(), cam.rotation_euler.copy())

    z_lo = max(0.2, min(all_z) - 0.15)
    z_hi = max(all_z) + 0.15
    print(
        f"AUTO_FRAMING dirs={[k for k, _ in dir_items]} span={span:.3f} "
        f"ortho_scale={ortho_scale:.4f} depth_range=[{z_lo:.2f},{z_hi:.2f}]",
        flush=True,
    )
    if foot_zs:
        print(f"SEQ_FOOT_Z min={min(foot_zs):.4f} max={max(foot_zs):.4f}", flush=True)
    if staff_bot_zs:
        print(f"SEQ_STAFF_BOT_Z min={min(staff_bot_zs):.4f}", flush=True)
    framing_info = {
        "ortho_scale": float(ortho_scale),
        "v_mid": float(v_mid),
        "u_mids": {d: float(u) for d, (u, _) in per_dir_uv.items()},
        "z_lo": float(z_lo),
        "z_hi": float(z_hi),
    }
    return ortho_scale, z_lo, z_hi, cam_poses, framing_info


def _lock_framing_from_meta(
    cam: bpy.types.Object,
    mesh_obs: list[bpy.types.Object],
    sample_frames: list[int],
    dir_items: list[tuple[str, Vector]],
    meta_path: str,
    cam_dist: float = 3.20,
):
    """Reuse exact ortho_scale, ground baseline v_mid, and u_mids from a reference sprite_meta.json."""
    with open(meta_path, encoding="utf-8") as mf:
        fr = json.load(mf)["framing"]
    ortho_scale = float(fr["ortho_scale"])
    v_mid = float(fr["v_mid"])
    u_mids = fr["u_mids"]
    z_lo = float(fr["z_lo"])
    z_hi = float(fr["z_hi"])

    sc = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    init_center = Vector((0.0, 0.0, 0.62))
    cam_poses = {}
    half = 0.5 * ortho_scale
    min_margin = 1.0
    per_dir_margins = {}
    foot_zs, staff_bot_zs = [], []

    for dir_name, cam_dir in dir_items:
        d = cam_dir.normalized()
        cam.location = init_center + d * cam_dist
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        cm = cam.matrix_world.to_3x3()
        u_mid = float(u_mids.get(dir_name, 0.0))
        loc = cam.location + cm.col[0].xyz * u_mid + cm.col[1].xyz * v_mid
        cam.location = loc
        bpy.context.view_layer.update()
        cam_poses[dir_name] = (loc.copy(), cam.rotation_euler.copy())

        inv_cam = cam.matrix_world.inverted()
        dir_margin = 1.0
        for f in sample_frames:
            sc.frame_set(f)
            bpy.context.view_layer.update()
            for ob in mesh_obs:
                ev = ob.evaluated_get(depsgraph)
                me = ev.to_mesh()
                mw = ev.matrix_world
                is_body = "body" in ob.name.lower()
                is_staff = any(k in ob.name.lower() for k in ("staff", "weapon", "sword"))
                z_list = []
                for vt in me.vertices:
                    wco = mw @ vt.co
                    cco = inv_cam @ wco
                    mx = min(half - abs(cco.x), half - abs(cco.y)) / ortho_scale
                    if mx < min_margin:
                        min_margin = mx
                    if mx < dir_margin:
                        dir_margin = mx
                    if is_body or is_staff:
                        z_list.append(wco.z)
                ev.to_mesh_clear()
                if z_list:
                    if is_body:
                        foot_zs.append(min(z_list))
                    if is_staff:
                        staff_bot_zs.append(min(z_list))
        per_dir_margins[dir_name] = round(float(dir_margin), 4)

    print(
        f"FRAMING_LOCKED from={os.path.basename(meta_path)} ortho_scale={ortho_scale:.4f} "
        f"min_margin_frac={min_margin:.4f} per_dir={per_dir_margins}",
        flush=True,
    )
    if foot_zs:
        print(f"SEQ_FOOT_Z min={min(foot_zs):.4f} max={max(foot_zs):.4f}", flush=True)
    if staff_bot_zs:
        print(f"SEQ_STAFF_BOT_Z min={min(staff_bot_zs):.4f}", flush=True)
    return ortho_scale, z_lo, z_hi, cam_poses, fr


def _aim_cam_and_key_light(cam: bpy.types.Object, loc: Vector, rot, sun: bpy.types.Object | None):
    cam.location = loc
    cam.rotation_euler = rot
    bpy.context.view_layer.update()
    if sun is not None:
        cm = cam.matrix_world.to_3x3()
        cam_right, cam_up, cam_back = cm.col[0].xyz, cm.col[1].xyz, cm.col[2].xyz
        sun_dir = (-0.35 * cam_right + 0.55 * cam_up + 0.76 * cam_back).normalized()
        sun.location = sun_dir * 4.0
        sun.rotation_euler = (-sun_dir).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--armature", default="ARM_Humanoid")
    p.add_argument("--action", default=None, help="Existing action name (e.g. Walk_Ready). Omit to build Idle_Pixel.")
    p.add_argument("--cycle-frames", type=int, default=60)
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--pixel-amp", type=float, default=2.8)
    p.add_argument("--weapon-style", default="staff", choices=("staff", "greatsword", "bow"))
    p.add_argument("--shadow-tint", type=float, nargs=3, default=(0.42, 0.30, 0.62))
    p.add_argument("--target-ppu", type=float, default=None, help="Enforce max(auto_ortho, pixel_size / target_ppu)")
    p.add_argument("--hd-size", type=int, default=256)
    p.add_argument("--pixel-size", type=int, default=64)
    p.add_argument("--cam-dir", type=float, nargs=3, default=(-0.20, -0.96, 0.16))
    p.add_argument("--directions", nargs="*", default=None, choices=list(DIR_VECTORS))
    p.add_argument("--framing-from", default=None, help="Path to reference sprite_meta.json to lock shared scale/pivot")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--tmp-dir", required=True)
    args = p.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)
    os.makedirs(args.tmp_dir, exist_ok=True)

    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE"
    r.film_transparent = True
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"

    arm_obj = bpy.data.objects[args.armature]
    arm_obj.animation_data_create()
    if args.action:
        act = bpy.data.actions[args.action]
        cycle_len = args.cycle_frames
    else:
        act = generic_anim.build_idle_ready(
            arm_obj, name="Idle_Pixel", frames=60, step=3, weapon_side="L",
            amp=args.pixel_amp, weapon_style=args.weapon_style,
        )
        cycle_len = 60
    arm_obj.animation_data.action = act

    for ob in bpy.data.objects:
        if "ground" in ob.name.lower() or "floor" in ob.name.lower():
            ob.hide_render = True

    sun = bpy.data.objects.get("Sun_Key")
    cam_d = bpy.data.cameras.new("Sprite_Ortho_Cam")
    cam_d.type = "ORTHO"
    cam = bpy.data.objects.new("Sprite_Ortho_Cam", cam_d)
    sc.collection.objects.link(cam)
    sc.camera = cam

    sample_frames = [1 + int(round(i * float(cycle_len) / float(args.frames))) for i in range(args.frames)]
    mesh_obs = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render]

    outline_mods = []
    for ob in mesh_obs:
        md = ob.modifiers.get("NPR_Outline")
        if md and md.show_render:
            md.show_render = False
            outline_mods.append(md)

    if args.directions:
        dir_items = [(d, DIR_VECTORS[d]) for d in args.directions]
        multi_dir = True
    else:
        dir_items = [("single", Vector(args.cam_dir))]
        multi_dir = False

    if args.framing_from:
        ortho_scale, z_lo, z_hi, cam_poses, framing_info = _lock_framing_from_meta(
            cam, mesh_obs, sample_frames, dir_items, args.framing_from
        )
    else:
        target_ortho = (float(args.pixel_size) / float(args.target_ppu)) if args.target_ppu else None
        ortho_scale, z_lo, z_hi, cam_poses, framing_info = _compute_multi_dir_framing(
            cam, mesh_obs, sample_frames, dir_items, target_ortho=target_ortho,
        )
    cam_d.ortho_scale = ortho_scale
    _configure_toon_for_concept(mesh_obs, shadow_tint=tuple(args.shadow_tint))

    r.resolution_x = args.hd_size
    r.resolution_y = args.hd_size
    r.resolution_percentage = 100

    mat_depth = _build_linear_depth_mat(z_min=z_lo, z_max=z_hi)
    mat_norm = _build_world_normal_mat()

    for dir_name, _ in dir_items:
        dir_tmp = os.path.join(args.tmp_dir, dir_name) if multi_dir else args.tmp_dir
        os.makedirs(dir_tmp, exist_ok=True)
        loc, rot = cam_poses[dir_name]
        _aim_cam_and_key_light(cam, loc, rot, sun)

        # Pass 1: Cel color
        bpy.context.view_layer.material_override = None
        sc.view_settings.view_transform = "Standard"
        sc.view_settings.look = "None"
        sc.eevee.taa_render_samples = 8
        r.filter_size = 0.75
        r.image_settings.color_depth = "8"
        for idx, f in enumerate(sample_frames):
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(dir_tmp, f"raw_cel_{idx:02d}.png")
            bpy.ops.render.render(write_still=True)

        # Pass 2: Linear depth
        bpy.context.view_layer.material_override = mat_depth
        sc.view_settings.view_transform = "Raw"
        sc.eevee.taa_render_samples = 1
        r.filter_size = 0.01
        r.image_settings.color_depth = "16"
        for idx, f in enumerate(sample_frames):
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(dir_tmp, f"raw_depth_{idx:02d}.png")
            bpy.ops.render.render(write_still=True)

        # Pass 3: World normals
        bpy.context.view_layer.material_override = mat_norm
        for idx, f in enumerate(sample_frames):
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(dir_tmp, f"raw_normal_{idx:02d}.png")
            bpy.ops.render.render(write_still=True)
        bpy.context.view_layer.material_override = None

        # Pass 4: Flat unlit BaseColor
        saved_links = _switch_to_flat_albedo(mesh_obs)
        sc.view_settings.view_transform = "Standard"
        r.image_settings.color_depth = "8"
        for idx, f in enumerate(sample_frames):
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(dir_tmp, f"raw_albedo_{idx:02d}.png")
            bpy.ops.render.render(write_still=True)
        _restore_from_flat_albedo(saved_links)
        print(f"DIR_4PASS_DONE dir={dir_name} frames={len(sample_frames)}", flush=True)

    for md in outline_mods:
        md.show_render = True

    meta_path = os.path.join(args.tmp_dir, "sprite_meta.json")
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump(
            {
                "frames": args.frames,
                "hd_size": args.hd_size,
                "pixel_size": args.pixel_size,
                "ortho_scale": float(ortho_scale),
                "z_lo": float(z_lo),
                "z_hi": float(z_hi),
                "directions": args.directions if multi_dir else None,
                "framing": framing_info,
            },
            mf,
            indent=2,
        )
    print("SPRITE_EXPORT_V2_DONE", flush=True)


if __name__ == "__main__":
    main()
