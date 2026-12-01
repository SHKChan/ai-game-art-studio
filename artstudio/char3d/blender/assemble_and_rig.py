# -*- coding: utf-8 -*-
"""Assemble Multi-View Pixal3D Mage Body + Standalone Staff, rig with 21-bone humanoid armature &
Weapon_Socket.L, lock cloak hem weights, bake animations, export rigged GLB/blend, and render checks."""

import math
import os
import sys
import bmesh
import bpy
import numpy as np
from mathutils import Vector, Matrix, Euler
from mathutils.geometry import intersect_point_line

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_3D_DIR = os.path.dirname(SCRIPTS_DIR)
# Override per character: ART3D_ASSET_DIR (asset folder) and ART3D_NAME (output file stem).
ASSET_DIR = os.environ.get("ART3D_ASSET_DIR") or os.path.join(REPO_3D_DIR, "assets", "chibi-mage")
ASSET_NAME = os.environ.get("ART3D_NAME", "chibi_mage")
ARMATURE_NAME = os.environ.get("ART3D_ARMATURE_NAME", "ARM_Humanoid")
BODY_H = float(os.environ.get("ART3D_BODY_H", "1.36"))
STAFF_H = float(os.environ.get("ART3D_STAFF_H", "1.28"))
STAFF_GRIP_FRAC = float(os.environ.get("ART3D_STAFF_GRIP_FRAC", "0.33"))
WEAPON_ALIGN_BROAD_X = os.environ.get("ART3D_WEAPON_ALIGN_BROAD_X", "0") == "1"
WEAPON_STYLE = os.environ.get("ART3D_WEAPON_STYLE", "staff")
GRIP_STRETCH = float(os.environ.get("ART3D_GRIP_STRETCH", "1.0"))
GRIP_Z_LO = float(os.environ.get("ART3D_GRIP_Z_LO", "0.085"))
GRIP_Z_HI = float(os.environ.get("ART3D_GRIP_Z_HI", "0.240"))
BLADE_STRETCH = float(os.environ.get("ART3D_BLADE_STRETCH", "1.0"))
BLADE_Z_LO = float(os.environ.get("ART3D_BLADE_Z_LO", "0.365"))
BLADE_Z_HI = float(os.environ.get("ART3D_BLADE_Z_HI", "0.855"))
HEAD_LOCK = os.environ.get("ART3D_HEAD_LOCK", "0") == "1"
# Optional explicit overrides (leave unset/0 to use generic_humanoid_rig auto-detection).
HEAD_LOCK_Z = float(os.environ.get("ART3D_HEAD_LOCK_Z", "0"))
_hem_env = os.environ.get("ART3D_HEM_Z", "").strip()
HEM_Z = float(_hem_env) if _hem_env else None

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
import generic_humanoid_rig as generic_rig
import generic_idle_anim as generic_anim

BODY_GLB = os.path.join(ASSET_DIR, "raw", "mage_body_raw.glb")
STAFF_GLB = os.path.join(ASSET_DIR, "raw", "mage_staff_raw.glb")
BLEND_OUT = os.path.join(ASSET_DIR, "outputs", f"{ASSET_NAME}_base_rigged.blend")
GLB_OUT = os.path.join(ASSET_DIR, "outputs", f"{ASSET_NAME}_base_rigged.glb")
RENDER_DIR = os.path.join(ASSET_DIR, "renders")
CONCEPT_PATH = os.path.join(ASSET_DIR, "concept", "concept_original.png")

RIG_SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")  # studio: vendored blender-skills (was ~/.agents/skills/...)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 1.0


def ensure_collection(name: str):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(col)
    return col


def move_to_collection(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


def _import_single_mesh(filepath: str, new_name: str, col) -> bpy.types.Object:
    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=filepath)
    added = [o for o in bpy.context.scene.objects if o not in before]
    meshes = [o for o in added if o.type == "MESH"]
    if not meshes:
        raise RuntimeError(f"No mesh in {filepath}")

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    if len(meshes) > 1:
        bpy.ops.object.join()
    ob = bpy.context.view_layer.objects.active
    ob.name = new_name
    ob.data.name = new_name + "_Mesh"

    for o in added:
        if o != ob and o.name in bpy.data.objects:
            bpy.data.objects.remove(o, do_unlink=True)

    # Weld split UV-seam vertices cleanly while keeping UV corners intact, and enforce outward normals
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-4)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(ob.data)
    bm.free()
    for p in ob.data.polygons:
        p.use_smooth = True

    move_to_collection(ob, col)
    return ob


def normalize_body(ob: bpy.types.Object, target_h: float = 1.36):
    co = np.array([v.co[:] for v in ob.data.vertices])
    lo, hi = co.min(axis=0), co.max(axis=0)
    sf = target_h / max(1e-4, hi[2] - lo[2])
    cx, cy = (lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5
    ob.location = Vector((-cx * sf, -cy * sf, -lo[2] * sf))
    ob.scale = Vector((sf, sf, sf))
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def normalize_and_straighten_staff(ob: bpy.types.Object, target_h: float = 1.48, grip_frac: float | None = None) -> Vector:
    """Straighten the staff shaft vertically along +Z and put grip point at local origin (0, 0, 0)."""
    co = np.array([v.co[:] for v in ob.data.vertices])
    lo, hi = co.min(axis=0), co.max(axis=0)
    sf = target_h / max(1e-4, hi[2] - lo[2])
    co_s = (co - np.array([(lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5, lo[2]])) * sf

    shaft_mask = (co_s[:, 2] >= 0.08) & (co_s[:, 2] <= 0.55)
    pts = co_s[shaft_mask]
    if len(pts) < 20:
        z0_s = float(co_s[:, 2].min())
        z1_s = float(co_s[:, 2].max())
        z_rel_s = (co_s[:, 2] - z0_s) / max(1e-4, z1_s - z0_s)
        pts = co_s[(z_rel_s >= 0.10) & (z_rel_s <= 0.85)]
    zs = pts[:, 2]
    ax, _ = np.polyfit(zs, pts[:, 0], 1)
    ay, _ = np.polyfit(zs, pts[:, 1], 1)
    shaft_dir = Vector((ax, ay, 1.0)).normalized()
    rot_q = shaft_dir.rotation_difference(Vector((0.0, 0.0, 1.0)))

    ob.location = Vector((-(lo[0] + hi[0]) * 0.5 * sf, -(lo[1] + hi[1]) * 0.5 * sf, -lo[2] * sf))
    ob.scale = Vector((sf, sf, sf))
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = rot_q
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
    ob.rotation_mode = "XYZ"

    if WEAPON_ALIGN_BROAD_X:
        co_rot = np.array([v.co[:] for v in ob.data.vertices])
        rz0, rz1 = float(co_rot[:, 2].min()), float(co_rot[:, 2].max())
        z_rel_rot = (co_rot[:, 2] - rz0) / max(1e-4, rz1 - rz0)
        blade_pts = co_rot[(z_rel_rot >= 0.35) & (z_rel_rot <= 0.85), :2]
        if len(blade_pts) >= 20:
            centered = blade_pts - blade_pts.mean(axis=0, keepdims=True)
            cov = centered.T @ centered
            eigvals, eigvecs = np.linalg.eigh(cov)
            major = eigvecs[:, int(np.argmax(eigvals))]
            ang = math.atan2(float(major[1]), float(major[0]))
            ob.rotation_euler = Euler((0.0, 0.0, -ang), "XYZ")
            bpy.ops.object.transform_apply(location=False, rotation=True, scale=False)
            co_chk = np.array([v.co[:] for v in ob.data.vertices])
            x_span = float(np.percentile(co_chk[:, 0], 98) - np.percentile(co_chk[:, 0], 2))
            y_span = float(np.percentile(co_chk[:, 1], 98) - np.percentile(co_chk[:, 1], 2))
            print(f"WEAPON_ALIGN_BROAD_X yaw_deg={-math.degrees(ang):.1f} x_span={x_span:.3f} y_span={y_span:.3f}", flush=True)

    if abs(GRIP_STRETCH - 1.0) > 1e-3 or abs(BLADE_STRETCH - 1.0) > 1e-3:
        co_g = np.array([v.co[:] for v in ob.data.vertices], dtype=np.float32)
        z0, z1 = float(co_g[:, 2].min()), float(co_g[:, 2].max())
        h_orig = max(1e-4, z1 - z0)
        ga = z0 + GRIP_Z_LO * h_orig
        gb = z0 + GRIP_Z_HI * h_orig
        ba = z0 + BLADE_Z_LO * h_orig
        bb = z0 + BLADE_Z_HI * h_orig
        extra_g = (GRIP_STRETCH - 1.0) * (gb - ga)
        extra_b = (BLADE_STRETCH - 1.0) * (bb - ba)
        z_orig = co_g[:, 2].copy()
        z_new = z_orig.copy()
        m_grip = (z_orig > ga) & (z_orig < gb)
        m_guard = (z_orig >= gb) & (z_orig <= ba)
        m_blade = (z_orig > ba) & (z_orig < bb)
        m_tip = z_orig >= bb
        z_new[m_grip] = ga + (z_orig[m_grip] - ga) * GRIP_STRETCH
        z_new[m_guard] = z_orig[m_guard] + extra_g
        z_new[m_blade] = ba + extra_g + (z_orig[m_blade] - ba) * BLADE_STRETCH
        z_new[m_tip] = z_orig[m_tip] + extra_g + extra_b
        co_g[:, 2] = z_new
        ob.data.vertices.foreach_set("co", co_g.ravel())
        ob.data.update()
        sf2 = target_h / max(1e-4, h_orig + extra_g + extra_b)
        ob.scale = Vector((sf2, sf2, sf2))
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        print(
            f"WEAPON_STRETCHED grip={GRIP_STRETCH:.2f} blade={BLADE_STRETCH:.2f} new_h={target_h:.3f}",
            flush=True,
        )

    co2 = np.array([v.co[:] for v in ob.data.vertices])
    z_min, z_max = float(co2[:, 2].min()), float(co2[:, 2].max())
    gf = STAFF_GRIP_FRAC if grip_frac is None else grip_frac
    grip_z = z_min + gf * (z_max - z_min)
    grip_band = co2[(co2[:, 2] >= grip_z - 0.06) & (co2[:, 2] <= grip_z + 0.06)]
    gx, gy = float(grip_band[:, 0].mean()), float(grip_band[:, 1].mean())
    ob.location = Vector((-gx, -gy, -grip_z))
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    print(f"STAFF_GRIP grip_frac={gf:.2f} local_z=[{z_min-grip_z:.3f},{z_max-grip_z:.3f}]", flush=True)
    return Vector((gx, gy, grip_z))


def _slice_center(co: np.ndarray, z0: float, z1: float, x_lim: tuple[float, float] | None = None) -> Vector:
    m = (co[:, 2] >= z0) & (co[:, 2] <= z1)
    if x_lim is not None:
        m &= (co[:, 0] >= x_lim[0]) & (co[:, 0] <= x_lim[1])
    pts = co[m]
    if len(pts) == 0:
        return Vector((0.0, 0.0, (z0 + z1) * 0.5))
    return Vector((float(pts[:, 0].mean()), float(pts[:, 1].mean()), float(pts[:, 2].mean())))


def build_chibi_armature(body_ob: bpy.types.Object, col_rig) -> tuple[bpy.types.Object, Vector]:
    """Measure Mage_Body proportions and construct a symmetric 21-bone humanoid skeleton + Weapon_Socket.L."""
    co = np.array([v.co[:] for v in body_ob.data.vertices])

    hips_pos = _slice_center(co, 0.34, 0.40, (-0.16, 0.16))
    hips_pos.x = 0.0
    waist_pos = _slice_center(co, 0.46, 0.52, (-0.15, 0.15))
    waist_pos.x = 0.0
    chest_pos = _slice_center(co, 0.60, 0.68, (-0.16, 0.16))
    chest_pos.x = 0.0
    neck_pos = Vector((0.0, chest_pos.y * 0.9, 0.73))
    head_base = Vector((0.0, -0.04, 0.79))
    head_top = Vector((0.0, -0.04, 1.16))

    arm_band = co[(co[:, 2] >= 0.42) & (co[:, 2] <= 0.68)]
    max_abs_x = float(max(abs(arm_band[:, 0].min()), abs(arm_band[:, 0].max())))
    wrist_pts_l = co[(co[:, 0] >= max_abs_x - 0.09) & (co[:, 0] <= max_abs_x - 0.03) & (co[:, 2] >= 0.40) & (co[:, 2] <= 0.62)]
    wrist_y = float(wrist_pts_l[:, 1].mean()) if len(wrist_pts_l) else -0.06
    wrist_z = float(wrist_pts_l[:, 2].mean()) if len(wrist_pts_l) else 0.48
    wrist_x = max_abs_x - 0.065

    shoulder_in = Vector((0.075, chest_pos.y, 0.64))
    upper_arm_head = Vector((0.155, (chest_pos.y + wrist_y) * 0.5, 0.635))
    elbow_pos = Vector(((upper_arm_head.x + wrist_x) * 0.5, (upper_arm_head.y + wrist_y) * 0.5 + 0.022, (upper_arm_head.z + wrist_z) * 0.5))
    wrist_pos = Vector((wrist_x, wrist_y, wrist_z))
    hand_tip = Vector((max_abs_x + 0.015, wrist_y, wrist_z - 0.025))

    foot_l_pts = co[(co[:, 2] >= 0.00) & (co[:, 2] <= 0.08) & (co[:, 0] > 0.01)]
    foot_x = float(foot_l_pts[:, 0].mean()) if len(foot_l_pts) else 0.105
    foot_y = float(foot_l_pts[:, 1].mean()) if len(foot_l_pts) else -0.095
    hip_x = foot_x * 0.85

    hip_l = Vector((hip_x, hips_pos.y, 0.35))
    knee_l = Vector((foot_x, hips_pos.y - 0.025, 0.19))
    ankle_l = Vector((foot_x, foot_y + 0.025, 0.07))
    toe_l = Vector((foot_x, foot_y - 0.075, 0.025))

    arm_data = bpy.data.armatures.new("ARM_ChibiMage_Data")
    arm_data.display_type = "OCTAHEDRAL"
    arm_obj = bpy.data.objects.new("ARM_ChibiMage", arm_data)
    move_to_collection(arm_obj, col_rig)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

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
        return b

    b_root = add_bone("Root", (0, 0, 0), (0, -0.20, 0), deform=False)
    b_hips = add_bone("Hips", hips_pos, waist_pos, parent=b_root)
    b_spine = add_bone("Spine", waist_pos, chest_pos, parent=b_hips, connected=True)
    b_chest = add_bone("Chest", chest_pos, neck_pos, parent=b_spine, connected=True)
    b_neck = add_bone("Neck", neck_pos, head_base, parent=b_chest, connected=True)
    add_bone("Head", head_base, head_top, parent=b_neck, connected=True)

    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        def mx(v):
            return Vector((v.x * sgn, v.y, v.z))
        b_sh = add_bone("Shoulder" + sfx, mx(shoulder_in), mx(upper_arm_head), parent=b_chest)
        b_ua = add_bone("UpperArm" + sfx, mx(upper_arm_head), mx(elbow_pos), parent=b_sh, connected=True)
        b_la = add_bone("LowerArm" + sfx, mx(elbow_pos), mx(wrist_pos), parent=b_ua, connected=True)
        b_hd = add_bone("Hand" + sfx, mx(wrist_pos), mx(hand_tip), parent=b_la, connected=True)
        if sfx == ".L":
            palm_pos = (mx(wrist_pos) + mx(hand_tip)) * 0.5 + Vector((0.0, -0.015, 0.0))
            add_bone("Weapon_Socket.L", palm_pos, palm_pos + Vector((0.0, 0.0, 0.14)), parent=b_hd, deform=False)

    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        def lx(v):
            return Vector((v.x * sgn, v.y, v.z))
        b_th = add_bone("Thigh" + sfx, lx(hip_l), lx(knee_l), parent=b_hips)
        b_sn = add_bone("Shin" + sfx, lx(knee_l), lx(ankle_l), parent=b_th, connected=True)
        add_bone("Foot" + sfx, lx(ankle_l), lx(toe_l), parent=b_sn, connected=True)

    bpy.ops.armature.select_all(action="SELECT")
    bpy.ops.armature.calculate_roll(type="GLOBAL_POS_Z")
    bpy.ops.object.mode_set(mode="OBJECT")

    palm_socket_pos = Vector(((wrist_pos.x + hand_tip.x) * 0.5, wrist_y - 0.015, (wrist_pos.z + hand_tip.z) * 0.5))
    return arm_obj, palm_socket_pos


def skin_body_and_attach_staff(arm_obj, body_ob, staff_ob):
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

    socket_bone = arm_obj.data.bones["Weapon_Socket.L"]
    socket_world = arm_obj.matrix_world @ socket_bone.head_local
    staff_ob.parent = None
    staff_ob.location = socket_world
    staff_ob.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()

    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    staff_ob.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.data.bones.active = socket_bone
    bpy.ops.object.parent_set(type="BONE", keep_transform=True)


def lock_cloak_hem_weights(body_ob: bpy.types.Object, arm_obj: bpy.types.Object):
    """Strip arm weights outside a cylinder (r <= 0.088m) around arm segments so wide cloak flaps stay grounded."""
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
        if (v_w.z < HEM_Z) or (_dist_to_arms(v_w) > 0.088):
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
    print(f"CLOAK_HEM_WEIGHTS_LOCKED verts={reassigned}", flush=True)
    if HEAD_LOCK_Z > 0:
        lock_head_weights(body_ob, HEAD_LOCK_Z)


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


def set_pose_world_targets(arm_obj, bone_aim_dirs: dict[str, Vector], bone_roll_deg: dict[str, float] | None = None):
    """Orient pose bones in hierarchical order so each bone's world Y axis aligns with target_w."""
    bpy.ops.object.select_all(action="DESELECT")
    arm_obj.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    for pb in arm_obj.pose.bones:
        if pb.name not in bone_aim_dirs:
            continue
        target_w = Vector(bone_aim_dirs[pb.name]).normalized()
        cur_mat_w = arm_obj.matrix_world @ pb.matrix
        cur_dir_w = (cur_mat_w.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
        delta_w = cur_dir_w.rotation_difference(target_w)
        bone_rot_w = cur_mat_w.to_3x3().to_quaternion()
        delta_local = bone_rot_w.inverted() @ delta_w @ bone_rot_w
        pb.rotation_quaternion = pb.rotation_quaternion @ delta_local
        if bone_roll_deg and pb.name in bone_roll_deg:
            twist = Matrix.Rotation(math.radians(bone_roll_deg[pb.name]), 3, "Y").to_quaternion()
            pb.rotation_quaternion = pb.rotation_quaternion @ twist
        bpy.context.view_layer.update()

    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()


def build_and_rig_humanoid(
    body_ob: bpy.types.Object,
    staff_ob: bpy.types.Object | None,
    col_rig: bpy.types.Collection,
    armature_name: str = ARMATURE_NAME,
    lock_head: bool = HEAD_LOCK,
    lock_head_z: float | None = HEAD_LOCK_Z if HEAD_LOCK_Z > 0 else None,
    hem_z_override: float | None = HEM_Z,
) -> tuple[bpy.types.Object, dict]:
    """Generic rig + skin + cloak/head weight locks + weapon socket attach."""
    overrides = {"hem_z": hem_z_override} if hem_z_override is not None else None
    arm_obj, landmarks = generic_rig.build_humanoid_armature(
        body_ob, col_rig, armature_name=armature_name, overrides=overrides
    )
    generic_rig.skin_humanoid_mesh(
        arm_obj, body_ob, landmarks, lock_cloak=True, lock_head=lock_head, lock_head_z=lock_head_z
    )
    if staff_ob is not None:
        generic_rig.attach_weapon(arm_obj, staff_ob, side="L")
    return arm_obj, landmarks


def create_animations(arm_obj):
    generic_anim.create_standard_animations(arm_obj, weapon_side="L", weapon_style=WEAPON_STYLE)


def setup_dark_fantasy_studio(col_studio):
    sc = bpy.context.scene
    world = bpy.data.worlds.new("Studio_World_DarkFantasy")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.85, 0.85, 0.90, 1.0)
        bg.inputs["Strength"].default_value = 0.62

    sun_d = bpy.data.lights.new("Sun_Key", type="SUN")
    sun_d.energy = 2.6
    sun_d.angle = math.radians(8.0)
    sun = bpy.data.objects.new("Sun_Key", sun_d)
    col_studio.objects.link(sun)
    sun_dir = Vector((-0.42, -0.84, 0.48)).normalized()
    sun.location = sun_dir * 4.0
    sun.rotation_euler = (-sun_dir).to_track_quat("-Z", "Y").to_euler()

    for nm, pos, en, col in (
        ("Area_Fill", Vector((2.2, -2.2, 1.4)), 60.0, (0.95, 0.94, 1.0)),
        ("Area_Rim", Vector((0.3, 2.3, 1.9)), 95.0, (0.86, 0.78, 1.0)),
    ):
        ld = bpy.data.lights.new(nm, type="AREA")
        ld.energy = en
        ld.size = 2.5
        ld.color = col
        lo = bpy.data.objects.new(nm, ld)
        col_studio.objects.link(lo)
        lo.location = pos
        lo.rotation_euler = (Vector((0.0, 0.0, 0.72)) - pos).to_track_quat("-Z", "Y").to_euler()

    bpy.ops.mesh.primitive_circle_add(vertices=48, radius=0.75, fill_type="NGON", location=(0.0, 0.0, -0.002))
    fl = bpy.context.active_object
    fl.name = "Studio_GroundShadow"
    move_to_collection(fl, col_studio)
    mf = bpy.data.materials.new("Mat_StudioFloor")
    mf.use_nodes = True
    bsdf = mf.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.82, 0.81, 0.86, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.92
    fl.data.materials.append(mf)


def _load_rgba_top_down(path: str) -> np.ndarray:
    im = bpy.data.images.load(path, check_existing=False)
    w, h = im.size
    arr = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(arr)
    bpy.data.images.remove(im)
    return arr.reshape(h, w, 4)[::-1, :, :].copy()


def _save_top_down_png(arr_top_down: np.ndarray, out_path: str):
    h, w, _ = arr_top_down.shape
    flipped = np.ascontiguousarray(arr_top_down[::-1, :, :], dtype=np.float32)
    im = bpy.data.images.new("TmpStitch", width=w, height=h, alpha=True)
    im.pixels.foreach_set(flipped.ravel())
    im.filepath_raw = out_path
    im.file_format = "PNG"
    im.save()
    bpy.data.images.remove(im)


def _resize_nn(arr: np.ndarray, size: int) -> np.ndarray:
    h, w, _ = arr.shape
    iy = (np.arange(size) * h) // size
    ix = (np.arange(size) * w) // size
    return arr[iy[:, None], ix[None, :], :]


def main():
    os.makedirs(os.path.dirname(BLEND_OUT), exist_ok=True)
    os.makedirs(RENDER_DIR, exist_ok=True)
    reset_scene()
    col_char = ensure_collection("COL_Character")
    col_rig = ensure_collection("COL_Rig")
    col_studio = ensure_collection("COL_Studio")

    body_ob = _import_single_mesh(BODY_GLB, "Mage_Body", col_char)
    normalize_body(body_ob, target_h=BODY_H)

    staff_ob = _import_single_mesh(STAFF_GLB, "Mage_Staff", col_char)
    normalize_and_straighten_staff(staff_ob, target_h=STAFF_H)

    arm_obj, _ = build_and_rig_humanoid(body_ob, staff_ob, col_rig)
    create_animations(arm_obj)
    bpy.ops.file.pack_all()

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
    setup_dark_fantasy_studio(col_studio)
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=BLEND_OUT)
    print(f"BASE_RIG_OK blend={BLEND_OUT} glb={GLB_OUT}", flush=True)


if __name__ == "__main__":
    main()
