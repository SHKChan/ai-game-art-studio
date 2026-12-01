# -*- coding: utf-8 -*-
"""Generic humanoid landmark detection, symmetric 22-bone armature builder,
automatic skinning with cloak-hem & optional rigid-headwear weight locking, and weapon socket attachment.

Designed to work across A-pose bipedal characters (chibi, stylized, standard) without hardcoded heights.
"""

import argparse
import os
import sys
import bpy
import numpy as np
from mathutils import Vector, Euler
from mathutils.geometry import intersect_point_line

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
RIG_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")  # studio: vendored blender-skills (was ~/.agents/skills/...)

STANDARD_BONES = {
    "utility": ["Root", "Weapon_Socket.L", "Weapon_Socket.R"],
    "deform": [
        "Hips", "Spine", "Chest", "Neck", "Head",
        "Shoulder.L", "UpperArm.L", "LowerArm.L", "Hand.L",
        "Shoulder.R", "UpperArm.R", "LowerArm.R", "Hand.R",
        "Thigh.L", "Shin.L", "Foot.L",
        "Thigh.R", "Shin.R", "Foot.R",
    ],
}


def _slice_center(co: np.ndarray, z0: float, z1: float, x_lim: tuple[float, float] | None = None) -> Vector:
    m = (co[:, 2] >= z0) & (co[:, 2] <= z1)
    if x_lim is not None:
        m &= (co[:, 0] >= x_lim[0]) & (co[:, 0] <= x_lim[1])
    pts = co[m]
    if len(pts) == 0:
        return Vector((0.0, 0.0, (z0 + z1) * 0.5))
    return Vector((float(pts[:, 0].mean()), float(pts[:, 1].mean()), float(pts[:, 2].mean())))


def _move_to_collection(obj: bpy.types.Object, col: bpy.types.Collection):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


def detect_body_landmarks(body_ob: bpy.types.Object, overrides: dict | None = None) -> dict:
    """Detect anatomical proportions and weight-lock thresholds from an A-pose mesh facing -Y, Z up."""
    co = np.array([(body_ob.matrix_world @ v.co)[:] for v in body_ob.data.vertices], dtype=np.float32)
    z_min = float(co[:, 2].min())
    z_max = float(co[:, 2].max())
    H = max(1e-3, z_max - z_min)

    # 1. Arms & hands detection in middle band
    arm_band = co[(co[:, 2] >= z_min + 0.28 * H) & (co[:, 2] <= z_min + 0.60 * H)]
    if len(arm_band) < 20:
        arm_band = co
    max_abs_x = float(max(abs(arm_band[:, 0].min()), abs(arm_band[:, 0].max())))

    tips = arm_band[np.abs(arm_band[:, 0]) >= max_abs_x - 0.035 * H]
    if len(tips) == 0:
        tips = arm_band[np.abs(arm_band[:, 0]) >= max_abs_x * 0.85]
    hand_z_min = float(np.percentile(tips[:, 2], 5))
    hand_z_mid = float(tips[:, 2].mean())
    hand_y = float(tips[:, 1].mean())

    wrist_pts = arm_band[
        (np.abs(arm_band[:, 0]) >= max_abs_x - 0.095 * H)
        & (np.abs(arm_band[:, 0]) <= max_abs_x - 0.040 * H)
        & (arm_band[:, 2] >= hand_z_min - 0.02 * H)
        & (arm_band[:, 2] <= hand_z_mid + 0.14 * H)
    ]
    wrist_x = max_abs_x - 0.055 * H
    wrist_z = float(wrist_pts[:, 2].mean()) if len(wrist_pts) else (hand_z_mid + 0.02 * H)
    wrist_y = float(wrist_pts[:, 1].mean()) if len(wrist_pts) else hand_y

    hem_z = max(z_min + 0.10 * H, hand_z_min - 0.022 * H)

    # 2. Neck pinch detection (decouples body proportions from tall hats/hoods)
    scan_lo = max(wrist_z + 0.10 * H, z_min + 0.48 * H)
    scan_hi = z_min + 0.68 * H
    best_z = z_min + 0.60 * H
    best_w = 1e9
    slab_thick = 0.025 * H
    step = 0.012 * H
    zc = scan_lo
    while zc <= scan_hi:
        slab = co[(co[:, 2] >= zc - slab_thick * 0.5) & (co[:, 2] <= zc + slab_thick * 0.5)]
        if len(slab) >= 20:
            w = float(np.percentile(slab[:, 0], 97) - np.percentile(slab[:, 0], 3))
            if w < best_w:
                best_w = w
                best_z = zc
        zc += step
    neck_z = float(np.clip(best_z, z_min + 0.50 * H, z_min + 0.66 * H))
    neck_rel = neck_z - z_min

    # 3. Feet detection
    foot_l_pts = co[(co[:, 2] >= z_min) & (co[:, 2] <= z_min + 0.075 * neck_rel) & (co[:, 0] > 0.01)]
    foot_x = float(foot_l_pts[:, 0].mean()) if len(foot_l_pts) else 0.13 * neck_rel
    foot_y = float(foot_l_pts[:, 1].mean()) if len(foot_l_pts) else -0.05 * neck_rel

    # 4. Anatomical joints scaled from neck_rel
    hips_z = z_min + 0.49 * neck_rel
    waist_z = z_min + 0.66 * neck_rel
    chest_z = z_min + 0.85 * neck_rel
    shoulder_z = z_min + 0.88 * neck_rel

    knee_z = z_min + 0.26 * neck_rel
    ankle_z = z_min + 0.095 * neck_rel
    toe_z = z_min + 0.032 * neck_rel

    head_base_z = neck_z + 0.045 * H
    head_top_z = min(z_min + 0.95 * H, neck_z + 0.36 * H)
    head_lock_z = head_base_z + 0.03 * H

    hips_c = _slice_center(co, hips_z - 0.03 * neck_rel, hips_z + 0.03 * neck_rel, (-0.20 * neck_rel, 0.20 * neck_rel))
    waist_c = _slice_center(co, waist_z - 0.03 * neck_rel, waist_z + 0.03 * neck_rel, (-0.20 * neck_rel, 0.20 * neck_rel))
    chest_c = _slice_center(co, chest_z - 0.04 * neck_rel, chest_z + 0.04 * neck_rel, (-0.20 * neck_rel, 0.20 * neck_rel))
    head_c = _slice_center(co, head_base_z, min(head_base_z + 0.14 * H, z_max), (-0.25 * neck_rel, 0.25 * neck_rel))

    hips_pos = Vector((0.0, hips_c.y, hips_z))
    waist_pos = Vector((0.0, waist_c.y, waist_z))
    chest_pos = Vector((0.0, chest_c.y, chest_z))
    neck_pos = Vector((0.0, chest_c.y * 0.9, neck_z))
    head_base = Vector((0.0, head_c.y, head_base_z))
    head_top = Vector((0.0, head_c.y, head_top_z))

    shoulder_in_x = 0.105 * neck_rel
    upper_arm_x = max(0.21 * neck_rel, min(0.26 * neck_rel, wrist_x * 0.56))
    shoulder_in = Vector((shoulder_in_x, chest_c.y, shoulder_z))
    upper_arm_head = Vector((upper_arm_x, (chest_c.y + wrist_y) * 0.5, shoulder_z - 0.005 * neck_rel))
    wrist_pos = Vector((wrist_x, wrist_y, wrist_z))
    elbow_pos = Vector((
        (upper_arm_head.x + wrist_pos.x) * 0.5,
        (upper_arm_head.y + wrist_pos.y) * 0.5 + 0.025 * neck_rel,
        (upper_arm_head.z + wrist_pos.z) * 0.5,
    ))
    hand_tip = Vector((max_abs_x + 0.012 * H, wrist_y, hand_z_mid - 0.015 * H))

    hip_x = max(0.05, foot_x * 0.85)
    hip_l = Vector((hip_x, hips_c.y, hips_z))
    knee_l = Vector((foot_x, hips_c.y - 0.028 * neck_rel, knee_z))
    ankle_l = Vector((foot_x, foot_y + 0.032 * neck_rel, ankle_z))
    toe_l = Vector((foot_x, foot_y - 0.085 * neck_rel, toe_z))

    landmarks = {
        "height": H,
        "z_min": z_min,
        "z_max": z_max,
        "neck_z": neck_z,
        "neck_rel": neck_rel,
        "hand_z_min": hand_z_min,
        "hand_z_mid": hand_z_mid,
        "hem_z": hem_z,
        "head_lock_z": head_lock_z,
        "arm_cyl_radius": 0.125 * neck_rel,
        "hips_pos": hips_pos,
        "waist_pos": waist_pos,
        "chest_pos": chest_pos,
        "neck_pos": neck_pos,
        "head_base": head_base,
        "head_top": head_top,
        "shoulder_in": shoulder_in,
        "upper_arm_head": upper_arm_head,
        "elbow_pos": elbow_pos,
        "wrist_pos": wrist_pos,
        "hand_tip": hand_tip,
        "hip_l": hip_l,
        "knee_l": knee_l,
        "ankle_l": ankle_l,
        "toe_l": toe_l,
        "foot_x": foot_x,
        "foot_y": foot_y,
    }
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                landmarks[k] = v

    print(
        f"LANDMARKS: H={H:.3f} neck_z={landmarks['neck_z']:.3f} hand_z_min={hand_z_min:.3f} "
        f"hem_z={landmarks['hem_z']:.3f} head_lock_z={landmarks['head_lock_z']:.3f} "
        f"wrist=({wrist_x:.3f},{wrist_y:.3f},{wrist_z:.3f}) foot=({foot_x:.3f},{foot_y:.3f})",
        flush=True,
    )
    return landmarks


def build_humanoid_armature(
    body_ob: bpy.types.Object,
    col_rig: bpy.types.Collection,
    armature_name: str = "ARM_Humanoid",
    overrides: dict | None = None,
) -> tuple[bpy.types.Object, dict]:
    """Construct a symmetric 22-bone humanoid skeleton (19 deform + Root + Weapon_Socket.L/.R)."""
    lm = detect_body_landmarks(body_ob, overrides=overrides)
    neck_rel = lm["neck_rel"]

    arm_data = bpy.data.armatures.new(f"{armature_name}_Data")
    arm_data.display_type = "OCTAHEDRAL"
    arm_obj = bpy.data.objects.new(armature_name, arm_data)
    _move_to_collection(arm_obj, col_rig)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    created_deform = []
    created_utility = []

    def add_bone(name, head, tail, parent=None, connected=False, deform=True):
        b = eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        if (b.tail - b.head).length < 1e-4:
            b.tail = b.head + Vector((0.0, 0.0, 0.05))
        b.use_deform = deform
        if parent is not None:
            b.parent = parent
            b.use_connect = connected
        (created_deform if deform else created_utility).append(name)
        return b

    b_root = add_bone("Root", (0, 0, 0), (0, -0.20, 0), deform=False)
    b_hips = add_bone("Hips", lm["hips_pos"], lm["waist_pos"], parent=b_root)
    b_spine = add_bone("Spine", lm["waist_pos"], lm["chest_pos"], parent=b_hips, connected=True)
    b_chest = add_bone("Chest", lm["chest_pos"], lm["neck_pos"], parent=b_spine, connected=True)
    b_neck = add_bone("Neck", lm["neck_pos"], lm["head_base"], parent=b_chest, connected=True)
    add_bone("Head", lm["head_base"], lm["head_top"], parent=b_neck, connected=True)

    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        def mx(v):
            return Vector((v.x * sgn, v.y, v.z))
        b_sh = add_bone("Shoulder" + sfx, mx(lm["shoulder_in"]), mx(lm["upper_arm_head"]), parent=b_chest)
        b_ua = add_bone("UpperArm" + sfx, mx(lm["upper_arm_head"]), mx(lm["elbow_pos"]), parent=b_sh, connected=True)
        b_la = add_bone("LowerArm" + sfx, mx(lm["elbow_pos"]), mx(lm["wrist_pos"]), parent=b_ua, connected=True)
        b_hd = add_bone("Hand" + sfx, mx(lm["wrist_pos"]), mx(lm["hand_tip"]), parent=b_la, connected=True)
        palm_pos = (mx(lm["wrist_pos"]) + mx(lm["hand_tip"])) * 0.5 + Vector((0.0, -0.015 * neck_rel, 0.0))
        add_bone(
            "Weapon_Socket" + sfx,
            palm_pos,
            palm_pos + Vector((0.0, 0.0, 0.18 * neck_rel)),
            parent=b_hd,
            deform=False,
        )

    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        def lx(v):
            return Vector((v.x * sgn, v.y, v.z))
        b_th = add_bone("Thigh" + sfx, lx(lm["hip_l"]), lx(lm["knee_l"]), parent=b_hips)
        b_sn = add_bone("Shin" + sfx, lx(lm["knee_l"]), lx(lm["ankle_l"]), parent=b_th, connected=True)
        add_bone("Foot" + sfx, lx(lm["ankle_l"]), lx(lm["toe_l"]), parent=b_sn, connected=True)

    bpy.ops.armature.select_all(action="SELECT")
    bpy.ops.armature.calculate_roll(type="GLOBAL_POS_Z")
    bpy.ops.object.mode_set(mode="OBJECT")

    # Verify mirrored roll across .L / .R; fix any divergence if present
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    for b in list(arm_data.edit_bones):
        if b.name.endswith(".L"):
            mr = arm_data.edit_bones.get(b.name[:-2] + ".R")
            if mr is not None:
                za, zb = b.z_axis, mr.z_axis
                if abs(za.x + zb.x) > 0.03 or abs(za.y - zb.y) > 0.03 or abs(za.z - zb.z) > 0.03:
                    # Target mirrored z-axis for right bone
                    target_z = Vector((-za.x, za.y, za.z)).normalized()
                    y_ax = (mr.tail - mr.head).normalized()
                    cur_z = (mr.z_axis - y_ax * mr.z_axis.dot(y_ax)).normalized()
                    tgt_z = (target_z - y_ax * target_z.dot(y_ax)).normalized()
                    if cur_z.length > 1e-4 and tgt_z.length > 1e-4:
                        ang = cur_z.angle(tgt_z)
                        if cur_z.cross(tgt_z).dot(y_ax) < 0:
                            ang = -ang
                        mr.roll += ang
    bpy.ops.object.mode_set(mode="OBJECT")

    # Organize Blender 5.3 bone collections
    col_def = arm_data.collections.new("Deform")
    col_util = arm_data.collections.new("Utility")
    for bn in created_deform:
        if bn in arm_data.bones:
            col_def.assign(arm_data.bones[bn])
    for bn in created_utility:
        if bn in arm_data.bones:
            col_util.assign(arm_data.bones[bn])

    return arm_obj, lm


def lock_cloak_hem_weights(body_ob: bpy.types.Object, arm_obj: bpy.types.Object, hem_z: float, cyl_radius: float = 0.088):
    """Strip arm weights outside a cylinder around arm segments or below hem_z so wide cloaks stay grounded."""
    arm_group_names = {"UpperArm.L", "LowerArm.L", "Hand.L", "UpperArm.R", "LowerArm.R", "Hand.R"}
    vg_hips = body_ob.vertex_groups.get("Hips")
    vg_spine = body_ob.vertex_groups.get("Spine")
    arm_vgs = [body_ob.vertex_groups[n] for n in arm_group_names if n in body_ob.vertex_groups]
    if not (vg_hips and vg_spine and arm_vgs):
        return

    segments = []
    for bn in arm_group_names:
        b = arm_obj.data.bones.get(bn)
        if b:
            segments.append((arm_obj.matrix_world @ b.head_local, arm_obj.matrix_world @ b.tail_local))

    def _dist_to_arms(pt: Vector) -> float:
        best = 999.0
        for a, b in segments:
            proj, t = intersect_point_line(pt, a, b)
            d = (pt - a).length if t < 0.0 else ((pt - b).length if t > 1.0 else (pt - proj).length)
            if d < best:
                best = d
        return best

    arm_idx = {g.index for g in arm_vgs}
    reassigned = 0
    for v in body_ob.data.vertices:
        v_w = body_ob.matrix_world @ v.co
        if (v_w.z < hem_z) or (_dist_to_arms(v_w) > cyl_radius):
            removed_w = sum(g.weight for g in v.groups if g.group in arm_idx)
            if removed_w > 1e-4:
                for g in arm_vgs:
                    g.remove([v.index])
                vg_hips.add([v.index], removed_w * 0.55, "ADD")
                vg_spine.add([v.index], removed_w * 0.45, "ADD")
                reassigned += 1

    bpy.ops.object.select_all(action="DESELECT")
    body_ob.select_set(True)
    bpy.context.view_layer.objects.active = body_ob
    bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)
    print(f"CLOAK_HEM_WEIGHTS_LOCKED hem_z={hem_z:.3f} r={cyl_radius:.3f} verts={reassigned}", flush=True)


def lock_head_weights(body_ob: bpy.types.Object, z_min: float):
    """Rigid hats/headwear: every vertex above z_min follows only the Head bone."""
    vg_head = body_ob.vertex_groups.get("Head")
    if vg_head is None:
        return
    others = [g for g in body_ob.vertex_groups if g.name != "Head"]
    idx = [v.index for v in body_ob.data.vertices if (body_ob.matrix_world @ v.co).z >= z_min]
    for g in others:
        g.remove(idx)
    vg_head.add(idx, 1.0, "REPLACE")
    print(f"HEAD_WEIGHTS_LOCKED z>={z_min:.3f} verts={len(idx)}", flush=True)


def skin_humanoid_mesh(
    arm_obj: bpy.types.Object,
    body_ob: bpy.types.Object,
    landmarks: dict,
    lock_cloak: bool = True,
    lock_head: bool = False,
    lock_head_z: float | None = None,
):
    """Bind body mesh to armature with heat+proxy fallback, fill unweighted verts, and apply lock filters."""
    if RIG_SCRIPTS not in sys.path:
        sys.path.insert(0, RIG_SCRIPTS)
    import bind_mesh

    res = bind_mesh.run(armature=arm_obj.name, meshes=[body_ob.name], method="auto", limit=4, clean=0.01)
    print("BIND_RESULT:", res, flush=True)

    deform_bones = [b for b in arm_obj.data.bones if b.use_deform]
    bone_mids = [(b.name, (arm_obj.matrix_world @ ((b.head_local + b.tail_local) * 0.5))) for b in deform_bones]
    unweighted_idx = [v.index for v in body_ob.data.vertices if sum(g.weight for g in v.groups) < 1e-4]
    if unweighted_idx:
        print(f"FIXING {len(unweighted_idx)} unweighted vertices via nearest deform bone", flush=True)
        for vi in unweighted_idx:
            vco = body_ob.matrix_world @ body_ob.data.vertices[vi].co
            best_name = min(bone_mids, key=lambda item: (item[1] - vco).length)[0]
            vg = body_ob.vertex_groups.get(best_name) or body_ob.vertex_groups.new(name=best_name)
            vg.add([vi], 1.0, "REPLACE")

    if lock_cloak:
        lock_cloak_hem_weights(body_ob, arm_obj, hem_z=landmarks["hem_z"], cyl_radius=landmarks["arm_cyl_radius"])

    if lock_head or (lock_head_z is not None and lock_head_z > 0):
        lz = lock_head_z if (lock_head_z is not None and lock_head_z > 0) else landmarks["head_lock_z"]
        lock_head_weights(body_ob, lz)


def add_knight_cloth_rig(arm_obj: bpy.types.Object, body_ob: bpy.types.Object) -> dict:
    """Idempotently add Cape_Upper/Mid/Lower + Tabard_Front deform bones and isolate cape/tabard/leg weights."""
    cloth_specs = [
        ("Cape_Upper", "Chest", False, (0.0, 0.085, 0.560), (0.0, 0.115, 0.410)),
        ("Cape_Mid", "Cape_Upper", True, (0.0, 0.115, 0.410), (0.0, 0.145, 0.270)),
        ("Cape_Lower", "Cape_Mid", True, (0.0, 0.145, 0.270), (0.0, 0.170, 0.125)),
        ("Tabard_Front", "Hips", False, (0.0, -0.118, 0.390), (0.0, -0.155, 0.165)),
    ]
    arm_data = arm_obj.data
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for name, parent_name, connected, head, tail in cloth_specs:
        b = eb.get(name) or eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.use_deform = True
        parent_b = eb.get(parent_name)
        if parent_b is not None:
            b.parent = parent_b
            b.use_connect = connected
    bpy.ops.armature.select_all(action="DESELECT")
    for name, *_ in cloth_specs:
        b = eb.get(name)
        if b is not None:
            b.select = True
            b.select_head = True
            b.select_tail = True
    bpy.ops.armature.calculate_roll(type="GLOBAL_POS_Z")
    bpy.ops.object.mode_set(mode="OBJECT")

    col_def = arm_data.collections.get("Deform") or arm_data.collections.new("Deform")
    for name, *_ in cloth_specs:
        if name in arm_data.bones:
            col_def.assign(arm_data.bones[name])

    cloth_names = [s[0] for s in cloth_specs]
    for gn in cloth_names:
        if gn not in body_ob.vertex_groups:
            body_ob.vertex_groups.new(name=gn)

    vg_map = {vg.name: vg for vg in body_ob.vertex_groups}
    cape_strip_names = [
        "Thigh.L", "Thigh.R", "Shin.L", "Shin.R", "Foot.L", "Foot.R",
        "UpperArm.L", "UpperArm.R", "LowerArm.L", "LowerArm.R", "Hand.L", "Hand.R",
        "Shoulder.L", "Shoulder.R", "Tabard_Front", "Hips", "Cape_Upper", "Cape_Mid", "Cape_Lower",
    ]
    tabard_strip_names = [
        "Thigh.L", "Thigh.R", "Shin.L", "Shin.R", "Foot.L", "Foot.R",
        "UpperArm.L", "UpperArm.R", "LowerArm.L", "LowerArm.R", "Hand.L", "Hand.R",
        "Shoulder.L", "Shoulder.R", "Cape_Upper", "Cape_Mid", "Cape_Lower",
        "Spine", "Chest", "Tabard_Front", "Hips",
    ]

    cape_count = 0
    tabard_count = 0
    leg_clean_count = 0
    mw = body_ob.matrix_world

    for v in body_ob.data.vertices:
        p = mw @ v.co
        idx = [v.index]
        is_cape = (
            (p.z < 0.38 and (p.y > 0.053 or (p.z < 0.345 and abs(p.x) > 0.142 and p.y > 0.025)))
            or (0.38 <= p.z < 0.57 and p.y > 0.062 and abs(p.x) <= 0.20)
        )
        is_tabard = (0.13 <= p.z <= 0.410) and (p.y < -0.099) and (abs(p.x) <= 0.095)

        if is_cape:
            for gn in cape_strip_names:
                if gn in vg_map:
                    vg_map[gn].remove(idx)
            if p.z >= 0.46:
                t_cape = float(np.clip((0.57 - p.z) / 0.11, 0.0, 1.0))
                vg_map["Cape_Upper"].add(idx, t_cape, "REPLACE")
                anchor = "Chest" if p.z >= 0.50 else "Spine"
                if anchor in vg_map and (1.0 - t_cape) > 1e-4:
                    vg_map[anchor].add(idx, 1.0 - t_cape, "ADD")
                other_anchor = "Spine" if anchor == "Chest" else "Chest"
                if other_anchor in vg_map:
                    vg_map[other_anchor].remove(idx)
            elif p.z >= 0.33:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                u = float(np.clip((0.46 - p.z) / 0.13, 0.0, 1.0))
                vg_map["Cape_Upper"].add(idx, 1.0 - u, "REPLACE")
                vg_map["Cape_Mid"].add(idx, u, "REPLACE")
            elif p.z >= 0.21:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                u = float(np.clip((0.33 - p.z) / 0.12, 0.0, 1.0))
                vg_map["Cape_Mid"].add(idx, 1.0 - u, "REPLACE")
                vg_map["Cape_Lower"].add(idx, u, "REPLACE")
            else:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                vg_map["Cape_Lower"].add(idx, 1.0, "REPLACE")
            cape_count += 1
        elif is_tabard:
            for gn in tabard_strip_names:
                if gn in vg_map:
                    vg_map[gn].remove(idx)
            t_tab = float(np.clip((0.405 - p.z) / 0.055, 0.0, 1.0))
            vg_map["Tabard_Front"].add(idx, t_tab, "REPLACE")
            if "Hips" in vg_map and (1.0 - t_tab) > 1e-4:
                vg_map["Hips"].add(idx, 1.0 - t_tab, "REPLACE")
            tabard_count += 1
        elif p.z < 0.24 and abs(p.x) > 0.035:
            opp = "R" if p.x > 0 else "L"
            for base in ("Thigh", "Shin", "Foot"):
                vg = vg_map.get(f"{base}.{opp}")
                if vg is not None:
                    vg.remove(idx)
            leg_clean_count += 1

    # Lock full chibi head/chin/jaw above neck scarf (z >= 0.785) to Head and blend collar (0.745..0.785)
    head_lock_count = 0
    vg_head = vg_map.get("Head")
    vg_neck = vg_map.get("Neck")
    if vg_head is not None:
        non_head = [g for g in body_ob.vertex_groups if g.name != "Head"]
        head_idx = [v.index for v in body_ob.data.vertices if (mw @ v.co).z >= 0.785]
        for g in non_head:
            g.remove(head_idx)
        vg_head.add(head_idx, 1.0, "REPLACE")
        head_lock_count = len(head_idx)
        if vg_neck is not None:
            collar_strip = [g for g in body_ob.vertex_groups if g.name not in ("Head", "Neck")]
            for v in body_ob.data.vertices:
                pz = (mw @ v.co).z
                if 0.745 <= pz < 0.785:
                    t = float(np.clip((pz - 0.745) / 0.040, 0.0, 1.0))
                    for g in collar_strip:
                        g.remove([v.index])
                    vg_head.add([v.index], t, "REPLACE")
                    vg_neck.add([v.index], 1.0 - t, "REPLACE")

    # Ensure zero unweighted vertices
    deform_bones = [b for b in arm_data.bones if b.use_deform]
    bone_mids = [(b.name, (arm_obj.matrix_world @ ((b.head_local + b.tail_local) * 0.5))) for b in deform_bones]
    unweighted = [v.index for v in body_ob.data.vertices if sum(g.weight for g in v.groups) < 1e-4]
    for vi in unweighted:
        vco = mw @ body_ob.data.vertices[vi].co
        best_name = min(bone_mids, key=lambda item: (item[1] - vco).length)[0]
        vg = vg_map.get(best_name) or body_ob.vertex_groups.new(name=best_name)
        vg.add([vi], 1.0, "REPLACE")

    bpy.ops.object.select_all(action="DESELECT")
    body_ob.select_set(True)
    bpy.context.view_layer.objects.active = body_ob
    bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)

    res = {
        "cape_verts": cape_count,
        "tabard_verts": tabard_count,
        "leg_cleaned": leg_clean_count,
        "unweighted_fixed": len(unweighted),
        "bones": len(arm_data.bones),
    }
    print(
        f"KNIGHT_CLOTH_RIG_OK cape_verts={cape_count} tabard_verts={tabard_count} "
        f"leg_cleaned={leg_clean_count} bones={len(arm_data.bones)}",
        flush=True,
    )
    return res


def add_archer_cloth_rig(arm_obj: bpy.types.Object, body_ob: bpy.types.Object) -> dict:
    """Idempotently add Cape_Upper/Mid/Lower + Tabard_Front deform bones and isolate elf-archer cape/tabard/leg weights."""
    cloth_specs = [
        ("Cape_Upper", "Chest", False, (0.0, 0.075, 0.450), (0.0, 0.105, 0.340)),
        ("Cape_Mid", "Cape_Upper", True, (0.0, 0.105, 0.340), (0.0, 0.130, 0.235)),
        ("Cape_Lower", "Cape_Mid", True, (0.0, 0.130, 0.235), (0.0, 0.155, 0.120)),
        ("Tabard_Front", "Hips", False, (0.0, -0.185, 0.390), (0.0, -0.215, 0.175)),
    ]
    arm_data = arm_obj.data
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones
    for name, parent_name, connected, head, tail in cloth_specs:
        b = eb.get(name) or eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.use_deform = True
        parent_b = eb.get(parent_name)
        if parent_b is not None:
            b.parent = parent_b
            b.use_connect = connected
    bpy.ops.armature.select_all(action="DESELECT")
    for name, *_ in cloth_specs:
        b = eb.get(name)
        if b is not None:
            b.select = True
            b.select_head = True
            b.select_tail = True
    bpy.ops.armature.calculate_roll(type="GLOBAL_POS_Z")
    bpy.ops.object.mode_set(mode="OBJECT")

    col_def = arm_data.collections.get("Deform") or arm_data.collections.new("Deform")
    for name, *_ in cloth_specs:
        if name in arm_data.bones:
            col_def.assign(arm_data.bones[name])

    cloth_names = [s[0] for s in cloth_specs]
    for gn in cloth_names:
        if gn not in body_ob.vertex_groups:
            body_ob.vertex_groups.new(name=gn)

    vg_map = {vg.name: vg for vg in body_ob.vertex_groups}
    cape_strip_names = [
        "Thigh.L", "Thigh.R", "Shin.L", "Shin.R", "Foot.L", "Foot.R",
        "UpperArm.L", "UpperArm.R", "LowerArm.L", "LowerArm.R", "Hand.L", "Hand.R",
        "Shoulder.L", "Shoulder.R", "Tabard_Front", "Hips", "Cape_Upper", "Cape_Mid", "Cape_Lower",
    ]
    tabard_strip_names = [
        "Thigh.L", "Thigh.R", "Shin.L", "Shin.R", "Foot.L", "Foot.R",
        "UpperArm.L", "UpperArm.R", "LowerArm.L", "LowerArm.R", "Hand.L", "Hand.R",
        "Shoulder.L", "Shoulder.R", "Cape_Upper", "Cape_Mid", "Cape_Lower",
        "Spine", "Chest", "Tabard_Front", "Hips",
    ]

    cape_count = 0
    tabard_count = 0
    leg_clean_count = 0
    mw = body_ob.matrix_world

    for v in body_ob.data.vertices:
        p = mw @ v.co
        idx = [v.index]
        # Keep quiver (z >= 0.46) anchored to Chest/Spine; isolate flowing back cape below z=0.46
        is_cape = (
            (p.z < 0.37 and (p.y > 0.048 or (p.z < 0.35 and abs(p.x) > 0.140 and p.y > 0.022)))
            or (0.37 <= p.z < 0.46 and p.y > 0.056 and abs(p.x) <= 0.21)
        )
        # Front green/gold tabard hangs cleanly in front of thighs (y < -0.145, |x| <= 0.085)
        is_tabard = (0.14 <= p.z <= 0.395) and (p.y < -0.145) and (abs(p.x) <= 0.085)

        if is_cape:
            for gn in cape_strip_names:
                if gn in vg_map:
                    vg_map[gn].remove(idx)
            if p.z >= 0.38:
                t_cape = float(np.clip((0.46 - p.z) / 0.08, 0.0, 1.0))
                vg_map["Cape_Upper"].add(idx, t_cape, "REPLACE")
                anchor = "Chest" if p.z >= 0.42 else "Spine"
                if anchor in vg_map and (1.0 - t_cape) > 1e-4:
                    vg_map[anchor].add(idx, 1.0 - t_cape, "ADD")
                other_anchor = "Spine" if anchor == "Chest" else "Chest"
                if other_anchor in vg_map:
                    vg_map[other_anchor].remove(idx)
            elif p.z >= 0.29:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                u = float(np.clip((0.38 - p.z) / 0.09, 0.0, 1.0))
                vg_map["Cape_Upper"].add(idx, 1.0 - u, "REPLACE")
                vg_map["Cape_Mid"].add(idx, u, "REPLACE")
            elif p.z >= 0.20:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                u = float(np.clip((0.29 - p.z) / 0.09, 0.0, 1.0))
                vg_map["Cape_Mid"].add(idx, 1.0 - u, "REPLACE")
                vg_map["Cape_Lower"].add(idx, u, "REPLACE")
            else:
                for gn in ("Chest", "Spine"):
                    if gn in vg_map:
                        vg_map[gn].remove(idx)
                vg_map["Cape_Lower"].add(idx, 1.0, "REPLACE")
            cape_count += 1
        elif is_tabard:
            for gn in tabard_strip_names:
                if gn in vg_map:
                    vg_map[gn].remove(idx)
            t_tab = float(np.clip((0.395 - p.z) / 0.055, 0.0, 1.0))
            vg_map["Tabard_Front"].add(idx, t_tab, "REPLACE")
            if "Hips" in vg_map and (1.0 - t_tab) > 1e-4:
                vg_map["Hips"].add(idx, 1.0 - t_tab, "REPLACE")
            tabard_count += 1
        elif p.z < 0.24 and abs(p.x) > 0.035:
            opp = "R" if p.x > 0 else "L"
            for base in ("Thigh", "Shin", "Foot"):
                vg = vg_map.get(f"{base}.{opp}")
                if vg is not None:
                    vg.remove(idx)
            leg_clean_count += 1

    # Lock full chibi head/chin/jaw above neck scarf (z >= 0.785) to Head and blend collar (0.745..0.785)
    head_lock_count = 0
    vg_head = vg_map.get("Head")
    vg_neck = vg_map.get("Neck")
    if vg_head is not None:
        non_head = [g for g in body_ob.vertex_groups if g.name != "Head"]
        head_idx = [v.index for v in body_ob.data.vertices if (mw @ v.co).z >= 0.785]
        for g in non_head:
            g.remove(head_idx)
        vg_head.add(head_idx, 1.0, "REPLACE")
        head_lock_count = len(head_idx)
        if vg_neck is not None:
            collar_strip = [g for g in body_ob.vertex_groups if g.name not in ("Head", "Neck")]
            for v in body_ob.data.vertices:
                pz = (mw @ v.co).z
                if 0.745 <= pz < 0.785:
                    t = float(np.clip((pz - 0.745) / 0.040, 0.0, 1.0))
                    for g in collar_strip:
                        g.remove([v.index])
                    vg_head.add([v.index], t, "REPLACE")
                    vg_neck.add([v.index], 1.0 - t, "REPLACE")

    deform_bones = [b for b in arm_data.bones if b.use_deform]
    bone_mids = [(b.name, (arm_obj.matrix_world @ ((b.head_local + b.tail_local) * 0.5))) for b in deform_bones]
    unweighted = [v.index for v in body_ob.data.vertices if sum(g.weight for g in v.groups) < 1e-4]
    for vi in unweighted:
        vco = mw @ body_ob.data.vertices[vi].co
        best_name = min(bone_mids, key=lambda item: (item[1] - vco).length)[0]
        vg = vg_map.get(best_name) or body_ob.vertex_groups.new(name=best_name)
        vg.add([vi], 1.0, "REPLACE")

    bpy.ops.object.select_all(action="DESELECT")
    body_ob.select_set(True)
    bpy.context.view_layer.objects.active = body_ob
    bpy.ops.object.vertex_group_limit_total(group_select_mode="ALL", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="ALL", lock_active=False)

    res = {
        "cape_verts": cape_count,
        "tabard_verts": tabard_count,
        "leg_cleaned": leg_clean_count,
        "unweighted_fixed": len(unweighted),
        "bones": len(arm_data.bones),
    }
    print(
        f"ARCHER_CLOTH_RIG_OK cape_verts={cape_count} tabard_verts={tabard_count} "
        f"leg_cleaned={leg_clean_count} bones={len(arm_data.bones)}",
        flush=True,
    )
    return res


def attach_weapon(arm_obj: bpy.types.Object, weapon_ob: bpy.types.Object, side: str = "L"):
    """Rigidly parent a weapon mesh to Weapon_Socket.L or Weapon_Socket.R."""
    sock_name = f"Weapon_Socket.{side.upper()}"
    socket_bone = arm_obj.data.bones[sock_name]
    socket_world = arm_obj.matrix_world @ socket_bone.head_local
    weapon_ob.parent = None
    weapon_ob.location = socket_world
    weapon_ob.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    weapon_ob.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.data.bones.active = socket_bone
    bpy.ops.object.parent_set(type="BONE", keep_transform=True)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--body", required=True, help="Body mesh object name in current blend or GLB path")
    p.add_argument("--weapon", default=None, help="Optional weapon mesh object name or GLB path")
    p.add_argument("--side", default="L", choices=("L", "R"))
    p.add_argument("--armature-name", default="ARM_Humanoid")
    p.add_argument("--lock-head", action="store_true")
    p.add_argument("--lock-head-z", type=float, default=None)
    p.add_argument("--no-cloak-lock", action="store_true")
    p.add_argument("--save", default=None)
    args = p.parse_args(argv)

    col_rig = bpy.data.collections.get("COL_Rig") or bpy.context.scene.collection
    col_char = bpy.data.collections.get("COL_Character") or bpy.context.scene.collection

    if args.body.lower().endswith((".glb", ".gltf")) and os.path.exists(args.body):
        import assemble_and_rig as base_rig
        body_ob = base_rig._import_single_mesh(args.body, "Body", col_char)
        base_rig.normalize_body(body_ob, target_h=1.25)
    else:
        body_ob = bpy.data.objects[args.body]

    weapon_ob = None
    if args.weapon:
        if args.weapon.lower().endswith((".glb", ".gltf")) and os.path.exists(args.weapon):
            import assemble_and_rig as base_rig
            weapon_ob = base_rig._import_single_mesh(args.weapon, "Weapon", col_char)
            base_rig.normalize_and_straighten_staff(weapon_ob, target_h=1.10)
        else:
            weapon_ob = bpy.data.objects[args.weapon]

    arm_obj, lm = build_humanoid_armature(body_ob, col_rig, armature_name=args.armature_name)
    skin_humanoid_mesh(
        arm_obj,
        body_ob,
        lm,
        lock_cloak=not args.no_cloak_lock,
        lock_head=args.lock_head,
        lock_head_z=args.lock_head_z,
    )
    if weapon_ob is not None:
        attach_weapon(arm_obj, weapon_ob, side=args.side)

    if args.save:
        os.makedirs(os.path.dirname(os.path.abspath(args.save)), exist_ok=True)
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=args.save)
    print(f"GENERIC_RIG_OK armature={arm_obj.name} bones={len(arm_obj.data.bones)}", flush=True)


if __name__ == "__main__":
    main()
