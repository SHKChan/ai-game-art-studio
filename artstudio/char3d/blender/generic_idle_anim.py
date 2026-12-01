# -*- coding: utf-8 -*-
"""Generic, rig-agnostic humanoid idle & spell-cast animation generator for Blender 5.3.

Creates seamless cyclic 30fps actions (`Idle_Ready`, `Idle_Unarmed`, `Cast_Spell`) with
breathing weight shift, planted-foot knee compensation, phase-lagged spine/head/arms,
and NLA export support for glTF. Works on ARM_Humanoid, ARM_ChibiMage, or standard rigs.
"""

import argparse
import math
import os
import re
import sys
import bpy
import numpy as np
from mathutils import Matrix, Vector

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))

ROLE_PATTERNS = {
    "root": r"^(root)$",
    "hips": r"^(hips|pelvis|mixamorig:hips|lowertorso)$",
    "spine": r"^(spine|spine_01|spine\.001|mixamorig:spine)$",
    "chest": r"^(chest|spine_02|spine\.002|uppertorso|mixamorig:spine1|mixamorig:spine2)$",
    "neck": r"^(neck|neck_01|mixamorig:neck)$",
    "head": r"^(head|mixamorig:head)$",
    "shoulder.L": r"^(shoulder\.l|clavicle_l|mixamorig:leftshoulder)$",
    "shoulder.R": r"^(shoulder\.r|clavicle_r|mixamorig:rightshoulder)$",
    "upper_arm.L": r"^(upperarm\.l|upper_arm\.l|upperarm_l|leftupperarm|mixamorig:leftarm)$",
    "upper_arm.R": r"^(upperarm\.r|upper_arm\.r|upperarm_r|rightupperarm|mixamorig:rightarm)$",
    "lower_arm.L": r"^(lowerarm\.l|forearm\.l|lowerarm_l|leftlowerarm|mixamorig:leftforearm)$",
    "lower_arm.R": r"^(lowerarm\.r|forearm\.r|lowerarm_r|rightlowerarm|mixamorig:rightforearm)$",
    "hand.L": r"^(hand\.l|hand_l|lefthand|mixamorig:lefthand)$",
    "hand.R": r"^(hand\.r|hand_r|righthand|mixamorig:righthand)$",
    "weapon_socket.L": r"^(weapon_socket\.l|weapon_l|hand_l_socket)$",
    "weapon_socket.R": r"^(weapon_socket\.r|weapon_r|hand_r_socket)$",
    "thigh.L": r"^(thigh\.l|thigh_l|upperleg\.l|leftupperleg|mixamorig:leftupleg)$",
    "thigh.R": r"^(thigh\.r|thigh_r|upperleg\.r|rightupperleg|mixamorig:rightupleg)$",
    "shin.L": r"^(shin\.l|calf_l|lowerleg\.l|leftlowerleg|mixamorig:leftleg)$",
    "shin.R": r"^(shin\.r|calf_r|lowerleg\.r|rightlowerleg|mixamorig:rightleg)$",
    "foot.L": r"^(foot\.l|foot_l|leftfoot|mixamorig:leftfoot)$",
    "foot.R": r"^(foot\.r|foot_r|rightfoot|mixamorig:rightfoot)$",
    "cape_upper": r"^cape_upper$",
    "cape_mid": r"^cape_mid$",
    "cape_lower": r"^cape_lower$",
    "tabard_front": r"^tabard_front$",
}


def action_fcurves(act: bpy.types.Action):
    """Return F-curves across Blender 4.x (`act.fcurves`) and Blender 5.x layered actions."""
    if hasattr(act, "fcurves"):
        return list(act.fcurves)
    curves = []
    if hasattr(act, "layers"):
        for layer in act.layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", ()):
                    curves.extend(bag.fcurves)
    return curves


def resolve_bones(arm_obj: bpy.types.Object) -> dict[str, bpy.types.PoseBone]:
    """Map standard humanoid roles to pose bones on the given armature."""
    resolved = {}
    pbs = list(arm_obj.pose.bones)
    for role, pat_str in ROLE_PATTERNS.items():
        pat = re.compile(pat_str, re.I)
        match = next((pb for pb in pbs if pat.match(pb.name)), None)
        if match is not None:
            resolved[role] = match
    return resolved


def reset_pose(arm_obj: bpy.types.Object):
    """Reset all pose bones to identity quaternion and zero local offset."""
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()


def aim_bone_world(arm_obj: bpy.types.Object, pb: bpy.types.PoseBone, target_dir_w: Vector, roll_deg: float = 0.0):
    """Orient pose bone so its world +Y axis aligns with target_dir_w, with optional Y twist."""
    target_w = Vector(target_dir_w).normalized()
    cur_mat_w = arm_obj.matrix_world @ pb.matrix
    cur_dir_w = (cur_mat_w.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
    delta_w = cur_dir_w.rotation_difference(target_w)
    bone_rot_w = cur_mat_w.to_3x3().to_quaternion()
    delta_local = bone_rot_w.inverted() @ delta_w @ bone_rot_w
    pb.rotation_quaternion = pb.rotation_quaternion @ delta_local
    if abs(roll_deg) > 1e-4:
        twist = Matrix.Rotation(math.radians(roll_deg), 3, "Y").to_quaternion()
        pb.rotation_quaternion = pb.rotation_quaternion @ twist
    bpy.context.view_layer.update()


def rotate_bone_world(arm_obj: bpy.types.Object, pb: bpy.types.PoseBone, axis_w: tuple[float, float, float], deg: float):
    """Incrementally rotate a pose bone around a world axis through its head (roll-agnostic)."""
    if abs(deg) < 1e-5:
        return
    bpy.context.view_layer.update()
    mat_w = arm_obj.matrix_world @ pb.matrix
    bone_rot_w = mat_w.to_3x3().to_quaternion()
    delta_w = Matrix.Rotation(math.radians(deg), 3, Vector(axis_w).normalized()).to_quaternion()
    delta_local = bone_rot_w.inverted() @ delta_w @ bone_rot_w
    pb.rotation_quaternion = pb.rotation_quaternion @ delta_local
    bpy.context.view_layer.update()


def align_weapon_socket_forward(
    arm_obj: bpy.types.Object,
    pb_socket: bpy.types.PoseBone,
    ref_axis: tuple[float, float, float] = (1.0, 0.0, 0.0),
):
    """Twist weapon socket around its own Y axis so its local +X aligns toward ref_axis."""
    bpy.context.view_layer.update()
    ws_mat_w = arm_obj.matrix_world @ pb_socket.matrix
    cur_x_w = ws_mat_w.to_3x3() @ Vector((1.0, 0.0, 0.0))
    cur_y_w = (ws_mat_w.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
    ref_x = Vector(ref_axis).normalized()
    want_x_w = (ref_x - cur_y_w * ref_x.dot(cur_y_w)).normalized()
    cur_x_perp = (cur_x_w - cur_y_w * cur_x_w.dot(cur_y_w)).normalized()
    if want_x_w.length > 1e-4 and cur_x_perp.length > 1e-4:
        twist_q = cur_x_perp.rotation_difference(want_x_w)
        ws_rot_w = ws_mat_w.to_3x3().to_quaternion()
        pb_socket.rotation_quaternion = pb_socket.rotation_quaternion @ (ws_rot_w.inverted() @ twist_q @ ws_rot_w)
        bpy.context.view_layer.update()


def apply_hips_bob_grounded(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    dz: float,
    dx: float = 0.0,
    yaw_deg: float = 0.0,
    dy: float = 0.0,
):
    """Shift hips in world space and flex knees/ankles so boots remain planted on Z=0."""
    pb_hips = bones.get("hips")
    if pb_hips is None:
        return
    # Convert world delta into Hips local bone coordinates
    rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
    pb_hips.location = rest_rot_w.inverted() @ Vector((dx, dy, dz))
    if abs(yaw_deg) > 1e-4:
        rotate_bone_world(arm_obj, pb_hips, (0.0, 0.0, 1.0), yaw_deg)
    bpy.context.view_layer.update()

    if dz < -1e-5:
        for side in ("L", "R"):
            pb_th = bones.get(f"thigh.{side}")
            pb_sh = bones.get(f"shin.{side}")
            pb_ft = bones.get(f"foot.{side}")
            if not (pb_th and pb_sh):
                continue
            l_leg = max(0.08, pb_th.bone.length + pb_sh.bone.length)
            ratio = max(0.70, min(1.0, 1.0 - abs(dz) / l_leg))
            theta_deg = math.degrees(math.acos(ratio))
            # Facing -Y: negative world +X rotation tilts thigh forward (-Y), positive tilts shin back (+Y)
            rotate_bone_world(arm_obj, pb_th, (1.0, 0.0, 0.0), -theta_deg)
            rotate_bone_world(arm_obj, pb_sh, (1.0, 0.0, 0.0), 2.0 * theta_deg)
            if pb_ft:
                rotate_bone_world(arm_obj, pb_ft, (1.0, 0.0, 0.0), -theta_deg)


def _set_bezier_auto_clamped(act: bpy.types.Action):
    for fc in action_fcurves(act):
        for kp in fc.keyframe_points:
            kp.interpolation = "BEZIER"
            kp.handle_left_type = "AUTO_CLAMPED"
            kp.handle_right_type = "AUTO_CLAMPED"
        fc.update()


def _key_all_bones(arm_obj: bpy.types.Object, frame: int, hips_pb: bpy.types.PoseBone | None):
    for pb in arm_obj.pose.bones:
        pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
    if hips_pb is not None:
        hips_pb.keyframe_insert(data_path="location", frame=frame)


def get_ready_arm_aims(
    weapon_side: str = "L",
    weapon_style: str = "staff",
) -> tuple[dict[str, Vector], tuple[float, float, float]]:
    """Return world-space arm/socket aim vectors and socket alignment axis for the given weapon template."""
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    if weapon_style == "greatsword":
        aim_map = {
            f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.75, -0.55)),
            f"lower_arm.{weapon_side}": Vector((-sgn * 0.06, -0.72, 0.69)),
            f"hand.{weapon_side}": Vector((-sgn * 0.05, -0.25, 0.97)),
            f"weapon_socket.{weapon_side}": Vector((sgn * 0.10, 0.94, 0.33)),
            f"upper_arm.{other}": Vector((-sgn * 0.56, -0.14, -0.82)),
            f"lower_arm.{other}": Vector((-sgn * 0.36, -0.28, -0.89)),
            f"hand.{other}": Vector((-sgn * 0.24, -0.32, -0.92)),
        }
        return aim_map, (sgn * 0.08, 0.0, 0.997)
    if weapon_style == "bow":
        aim_map = {
            f"upper_arm.{weapon_side}": Vector((sgn * 0.44, -0.56, -0.70)),
            f"lower_arm.{weapon_side}": Vector((sgn * 0.12, -0.96, 0.24)),
            f"hand.{weapon_side}": Vector((sgn * 0.10, -0.97, 0.22)),
            f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.28, 0.94)),
            f"upper_arm.{other}": Vector((-sgn * 0.58, -0.16, -0.80)),
            f"lower_arm.{other}": Vector((-sgn * 0.50, -0.36, -0.78)),
            f"hand.{other}": Vector((-sgn * 0.44, -0.42, -0.79)),
        }
        return aim_map, (sgn * 0.85, -0.53, 0.0)
    aim_map = {
        f"upper_arm.{weapon_side}": Vector((sgn * 0.50, -0.40, -0.76)),
        f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.82, 0.48)),
        f"hand.{weapon_side}": Vector((sgn * 0.15, -0.95, 0.15)),
        f"weapon_socket.{weapon_side}": Vector((sgn * 0.28, 0.02, 0.96)),
        f"upper_arm.{other}": Vector((-sgn * 0.78, -0.22, -0.58)),
        f"lower_arm.{other}": Vector((-sgn * 0.72, -0.58, 0.35)),
        f"hand.{other}": Vector((-sgn * 0.65, -0.72, 0.22)),
    }
    return aim_map, (1.0, 0.0, 0.0)


def _pose_cloth_secondary(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    cape_x: tuple[float, float, float] = (0.0, 0.0, 0.0),
    cape_y: tuple[float, float, float] = (0.0, 0.0, 0.0),
    cape_z: tuple[float, float, float] = (0.0, 0.0, 0.0),
    tab_x: float = 0.0,
    tab_z: float = 0.0,
):
    """Apply optional secondary motion to Cape_Upper/Mid/Lower and Tabard_Front when present."""
    for idx, role in enumerate(("cape_upper", "cape_mid", "cape_lower")):
        pb = bones.get(role)
        if pb is not None:
            for ax, ang in (((1, 0, 0), cape_x[idx]), ((0, 1, 0), cape_y[idx]), ((0, 0, 1), cape_z[idx])):
                rotate_bone_world(arm_obj, pb, ax, ang)
    pb_tab = bones.get("tabard_front")
    if pb_tab is not None:
        rotate_bone_world(arm_obj, pb_tab, (1, 0, 0), tab_x)
        rotate_bone_world(arm_obj, pb_tab, (0, 0, 1), tab_z)


def _pose_idle_ready_frame(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    phase: float,
    weapon_side: str = "L",
    amp: float = 1.0,
    weapon_style: str = "staff",
):
    """Apply Idle_Ready pose for cyclic phase in [0, 2*pi]."""
    reset_pose(arm_obj)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"

    # 1. Grounded breathing hip bob (always <= 0 so feet never lift)
    dz = max(-0.022, -0.0055 * amp * (1.0 - math.cos(phase)) * 0.5)
    dx = 0.0040 * min(amp, 1.8) * math.sin(phase)
    hips_yaw = 1.3 * min(amp, 2.0) * math.sin(phase)
    apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, yaw_deg=hips_yaw)

    a_tor = min(amp, 2.2)
    a_hd = min(amp, 2.0)
    a_arm = min(amp, 2.4)

    # 2. Spine & chest breathing (slight chest lift on inhale)
    if "spine" in bones:
        rotate_bone_world(arm_obj, bones["spine"], (1, 0, 0), -1.8 * a_tor * math.sin(phase))
        rotate_bone_world(arm_obj, bones["spine"], (0, 1, 0), -1.1 * a_tor * math.sin(phase))
    if "chest" in bones:
        rotate_bone_world(arm_obj, bones["chest"], (1, 0, 0), -2.0 * a_tor * math.sin(phase - 0.25))

    # 3. Shoulders subtle breathing lift
    for side, s in (("L", 1.0), ("R", -1.0)):
        pb = bones.get(f"shoulder.{side}")
        if pb:
            rotate_bone_world(arm_obj, pb, (0, 1, 0), s * 1.6 * a_tor * math.sin(phase - 0.35))

    # 4. Head counter-stabilized gentle look & nod (phase-lagged)
    if "head" in bones:
        rotate_bone_world(arm_obj, bones["head"], (1, 0, 0), 2.4 * a_hd * math.sin(phase - 0.55))
        rotate_bone_world(arm_obj, bones["head"], (0, 1, 0), 1.5 * a_hd * math.sin(phase - 0.70))
        rotate_bone_world(arm_obj, bones["head"], (0, 0, 1), 1.6 * a_hd * math.sin(phase - 0.85))

    # 5. Weapon arm & socket
    sway = math.sin(phase - 1.10)
    sway2 = math.sin(phase - 0.85)
    aim_map, align_ref = get_ready_arm_aims(weapon_side=weapon_side, weapon_style=weapon_style)
    for role in (
        f"upper_arm.{weapon_side}", f"lower_arm.{weapon_side}", f"hand.{weapon_side}",
        f"upper_arm.{other}", f"lower_arm.{other}", f"hand.{other}",
    ):
        pb = bones.get(role)
        if pb:
            aim_bone_world(arm_obj, pb, aim_map[role])

    # Add gentle tertiary arm sway
    if f"upper_arm.{weapon_side}" in bones:
        rotate_bone_world(arm_obj, bones[f"upper_arm.{weapon_side}"], (1, 0, 0), 1.5 * a_arm * sway2)
        rotate_bone_world(arm_obj, bones[f"upper_arm.{weapon_side}"], (0, 1, 0), sgn * 1.2 * a_arm * sway)
    if f"lower_arm.{weapon_side}" in bones:
        rotate_bone_world(arm_obj, bones[f"lower_arm.{weapon_side}"], (1, 0, 0), 1.2 * a_arm * sway)
    if f"upper_arm.{other}" in bones:
        rotate_bone_world(arm_obj, bones[f"upper_arm.{other}"], (1, 0, 0), -1.8 * a_arm * sway2)
        rotate_bone_world(arm_obj, bones[f"upper_arm.{other}"], (0, 1, 0), -sgn * 2.0 * a_arm * sway)
    if f"lower_arm.{other}" in bones:
        rotate_bone_world(arm_obj, bones[f"lower_arm.{other}"], (1, 0, 0), 2.2 * a_arm * sway)

    # Aim weapon socket last so weapon keeps subtle breathing motion and faces camera cleanly
    sock_pb = bones.get(f"weapon_socket.{weapon_side}")
    if sock_pb:
        ws_dir = aim_map[f"weapon_socket.{weapon_side}"].copy()
        if weapon_style == "greatsword":
            ws_dir.y += 0.010 * min(amp, 2.0) * sway2
            ws_dir.z += 0.015 * min(amp, 2.0) * sway
        else:
            ws_dir.x += sgn * 0.018 * min(amp, 2.0) * sway
            ws_dir.y += 0.015 * min(amp, 2.0) * sway2
        if weapon_style == "bow":
            ws_dir = aim_map[f"weapon_socket.{weapon_side}"].copy()
            ws_dir.x += sgn * 0.014 * min(amp, 2.0) * sway
            ws_dir.y += 0.018 * min(amp, 2.0) * sway2
            ws_dir.z += 0.010 * min(amp, 2.0) * sway
        aim_bone_world(arm_obj, sock_pb, ws_dir)
        align_weapon_socket_forward(arm_obj, sock_pb, ref_axis=align_ref)

    _pose_cloth_secondary(
        arm_obj,
        bones,
        cape_x=(
            1.5 + 1.5 * math.sin(phase - 0.6),
            1.0 + 2.0 * math.sin(phase - 1.1),
            0.8 + 2.5 * math.sin(phase - 1.6),
        ),
        tab_x=-1.0 - 1.0 * math.sin(phase - 0.5),
    )


def build_idle_ready(
    arm_obj: bpy.types.Object,
    name: str = "Idle_Ready",
    frames: int = 60,
    step: int = 3,
    weapon_side: str = "L",
    amp: float = 1.0,
    weapon_style: str = "staff",
) -> bpy.types.Action:
    """Create a seamless 60-frame @ 30fps ready idle action (with weapon held)."""
    bones = resolve_bones(arm_obj)
    act = bpy.data.actions.get(name) or bpy.data.actions.new(name)
    act.use_fake_user = True
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    sample_frames = list(range(1, frames + 1, step))
    if sample_frames[-1] != frames + 1:
        sample_frames.append(frames + 1)

    for f in sample_frames:
        phase = 2.0 * math.pi * float(f - 1) / float(frames)
        _pose_idle_ready_frame(arm_obj, bones, phase, weapon_side=weapon_side, amp=amp, weapon_style=weapon_style)
        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def build_idle_unarmed(
    arm_obj: bpy.types.Object,
    name: str = "Idle_Unarmed",
    frames: int = 60,
    step: int = 3,
) -> bpy.types.Action:
    """Create a seamless 60-frame @ 30fps relaxed symmetrical unarmed breathing idle."""
    bones = resolve_bones(arm_obj)
    act = bpy.data.actions.get(name) or bpy.data.actions.new(name)
    act.use_fake_user = True
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    sample_frames = list(range(1, frames + 1, step))
    if sample_frames[-1] != frames + 1:
        sample_frames.append(frames + 1)

    for f in sample_frames:
        phase = 2.0 * math.pi * float(f - 1) / float(frames)
        reset_pose(arm_obj)
        dz = -0.0050 * (1.0 - math.cos(phase)) * 0.5
        dx = 0.0035 * math.sin(phase)
        apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, yaw_deg=1.1 * math.sin(phase))

        if "spine" in bones:
            rotate_bone_world(arm_obj, bones["spine"], (1, 0, 0), -1.8 * math.sin(phase))
        if "chest" in bones:
            rotate_bone_world(arm_obj, bones["chest"], (1, 0, 0), -2.0 * math.sin(phase - 0.25))
        if "head" in bones:
            rotate_bone_world(arm_obj, bones["head"], (1, 0, 0), 2.2 * math.sin(phase - 0.55))
            rotate_bone_world(arm_obj, bones["head"], (0, 1, 0), 1.4 * math.sin(phase - 0.70))

        sway = math.sin(phase - 1.0)
        for side, sgn in (("L", 1.0), ("R", -1.0)):
            if f"upper_arm.{side}" in bones:
                aim_bone_world(arm_obj, bones[f"upper_arm.{side}"], Vector((sgn * 0.62, -0.18, -0.76)))
                rotate_bone_world(arm_obj, bones[f"upper_arm.{side}"], (0, 1, 0), sgn * 1.8 * sway)
                rotate_bone_world(arm_obj, bones[f"upper_arm.{side}"], (1, 0, 0), 1.5 * sway)
            if f"lower_arm.{side}" in bones:
                aim_bone_world(arm_obj, bones[f"lower_arm.{side}"], Vector((sgn * 0.54, -0.45, -0.71)))
                rotate_bone_world(arm_obj, bones[f"lower_arm.{side}"], (1, 0, 0), 2.0 * sway)
            if f"hand.{side}" in bones:
                aim_bone_world(arm_obj, bones[f"hand.{side}"], Vector((sgn * 0.50, -0.48, -0.72)))

        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def _new_clean_action(name: str) -> bpy.types.Action:
    """Create a fresh action, removing any prior action of the same name so no stale keyframes remain."""
    old = bpy.data.actions.get(name)
    if old is not None:
        bpy.data.actions.remove(old)
    act = bpy.data.actions.new(name)
    act.use_fake_user = True
    return act


def _ground_hips_to_lowest_foot(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    rest_foot_z: float,
):
    """Adjust Hips vertical offset so the lowest foot bone joint sits cleanly at rest_foot_z."""
    pb_hips = bones.get("hips")
    if pb_hips is None:
        return
    bpy.context.view_layer.update()
    zs = []
    for side in ("L", "R"):
        pb_f = bones.get(f"foot.{side}")
        if pb_f:
            zs.append((arm_obj.matrix_world @ pb_f.head).z)
            zs.append((arm_obj.matrix_world @ pb_f.tail).z)
    if not zs:
        return
    delta_z = rest_foot_z - min(zs)
    rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
    pb_hips.location = pb_hips.location + (rest_rot_w.inverted() @ Vector((0.0, 0.0, delta_z)))
    bpy.context.view_layer.update()


def _measure_rest_foot_z(arm_obj: bpy.types.Object, bones: dict[str, bpy.types.PoseBone]) -> float:
    reset_pose(arm_obj)
    rest_zs = []
    for side in ("L", "R"):
        pb_f = bones.get(f"foot.{side}")
        if pb_f:
            rest_zs.extend([(arm_obj.matrix_world @ pb_f.head).z, (arm_obj.matrix_world @ pb_f.tail).z])
    return min(rest_zs) if rest_zs else 0.02


def _pose_arm_aims(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    aim_map: dict[str, Vector],
    weapon_side: str = "L",
    align_ref_axis: tuple[float, float, float] = (1.0, 0.0, 0.0),
):
    other = "R" if weapon_side == "L" else "L"
    for role in (
        f"upper_arm.{weapon_side}", f"lower_arm.{weapon_side}", f"hand.{weapon_side}",
        f"upper_arm.{other}", f"lower_arm.{other}", f"hand.{other}",
    ):
        pb = bones.get(role)
        if pb and role in aim_map:
            aim_bone_world(arm_obj, pb, aim_map[role])
    ws_role = f"weapon_socket.{weapon_side}"
    sock_pb = bones.get(ws_role)
    if sock_pb and ws_role in aim_map:
        aim_bone_world(arm_obj, sock_pb, aim_map[ws_role])
        align_weapon_socket_forward(arm_obj, sock_pb, ref_axis=align_ref_axis)


def build_cast_spell(
    arm_obj: bpy.types.Object,
    name: str = "Cast_Spell",
    frames: int = 48,
    weapon_side: str = "L",
) -> bpy.types.Action:
    """Create a 48-frame-cycle (1..49) Cast_Spell action: raised-hand chant wind-up -> spell thrust -> recovery."""
    bones = resolve_bones(arm_obj)
    rest_foot_z = _measure_rest_foot_z(arm_obj, bones)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Frame 1 & Frame 49: exact Idle_Ready frame 1
    for f in (1, frames + 1):
        _pose_idle_ready_frame(arm_obj, bones, 0.0, weapon_side=weapon_side)
        _key_all_bones(arm_obj, f, bones.get("hips"))

    # Keyframes at [5, 9, 13, 17, 21, 25, 29, 33, 37, 41, 45] match 12-frame sprite sampling [1, 5, 9, ..., 45]
    cast_keys = [
        # f5 (sprite f1): 抬手起势 (begin lifting chanting hand)
        (5, -0.004, -0.004 * sgn, 0.0, 3.0 * sgn,
         (-1.5, 0.0, 2.0 * sgn), (-1.0, 0.0, 1.5 * sgn), (-2.0, 0.0, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.52, -0.36, -0.70)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.30, -0.76, 0.54)),
             f"hand.{weapon_side}": Vector((sgn * 0.18, -0.88, 0.32)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.30, 0.04, 0.95)),
             f"upper_arm.{other}": Vector((-sgn * 0.76, -0.35, 0.15)),
             f"lower_arm.{other}": Vector((-sgn * 0.54, -0.58, 0.58)),
             f"hand.{other}": Vector((-sgn * 0.38, -0.60, 0.68)),
         }),
        # f9 (sprite f2): 举手吟唱 1 / High Chant Pose (clear of hat brim across all 4 dirs)
        (9, -0.008, -0.006 * sgn, 0.0, 5.0 * sgn,
         (-3.5, 0.0, 4.0 * sgn), (-3.0, 0.0, 3.0 * sgn), (-5.0, 2.0 * sgn, -2.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.56, -0.34, -0.58)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.34, -0.68, 0.64)),
             f"hand.{weapon_side}": Vector((sgn * 0.22, -0.78, 0.56)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.32, 0.08, 0.94)),
             f"upper_arm.{other}": Vector((-sgn * 0.72, -0.42, 0.55)),
             f"lower_arm.{other}": Vector((-sgn * 0.40, -0.48, 0.78)),
             f"hand.{other}": Vector((-sgn * 0.24, -0.44, 0.86)),
         }),
        # f13 (sprite f3): 举手吟唱 2 / Chant Magic Pulse
        (13, -0.016, -0.009 * sgn, 0.004, 6.0 * sgn,
         (-4.5, -1.5 * sgn, 5.0 * sgn), (-3.5, 0.0, 4.0 * sgn), (-7.0, 3.5 * sgn, -3.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.58, -0.24, -0.64)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.36, -0.62, 0.68)),
             f"hand.{weapon_side}": Vector((sgn * 0.24, -0.74, 0.58)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.35, 0.14, 0.93)),
             f"upper_arm.{other}": Vector((-sgn * 0.68, -0.45, 0.58)),
             f"lower_arm.{other}": Vector((-sgn * 0.34, -0.46, 0.82)),
             f"hand.{other}": Vector((-sgn * 0.20, -0.42, 0.88)),
         }),
        # f17 (sprite f4): 吟唱聚能转蓄力 (sweep chanting hand down toward chest while coiling staff back)
        (17, -0.024, -0.011 * sgn, 0.006, 8.0 * sgn,
         (2.0, 0.0, 7.0 * sgn), (1.0, 0.0, 4.0 * sgn), (-5.0, 1.0 * sgn, -3.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.61, -0.08, -0.74)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.40, -0.52, 0.70)),
             f"hand.{weapon_side}": Vector((sgn * 0.27, -0.68, 0.60)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.36, 0.22, 0.90)),
             f"upper_arm.{other}": Vector((-sgn * 0.64, -0.52, 0.05)),
             f"lower_arm.{other}": Vector((-sgn * 0.32, -0.76, 0.54)),
             f"hand.{other}": Vector((-sgn * 0.14, -0.82, 0.54)),
         }),
        # f21 (sprite f5): 施法蓄力压低 / Pre-Attack Coil
        (21, -0.030, -0.012 * sgn, 0.008, 10.0 * sgn,
         (7.0, 0.0, 8.0 * sgn), (3.0, 0.0, 5.0 * sgn), (-5.0, 0.0, -4.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.64, 0.05, -0.76)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.44, -0.42, 0.72)),
             f"hand.{weapon_side}": Vector((sgn * 0.30, -0.60, 0.62)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.38, 0.30, 0.87)),
             f"upper_arm.{other}": Vector((-sgn * 0.58, -0.52, -0.58)),
             f"lower_arm.{other}": Vector((-sgn * 0.18, -0.84, 0.45)),
             f"hand.{other}": Vector((sgn * 0.05, -0.86, 0.45)),
         }),
        # f25 (sprite f6): 施法攻击爆发 / snap thrust forward-diagonal
        (25, -0.008, 0.014 * sgn, -0.008, -9.0 * sgn,
         (10.0, 0.0, -10.0 * sgn), (4.0, 0.0, -8.0 * sgn), (-8.0, 0.0, 6.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.44, -0.76, 0.22)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.24, -0.90, 0.24)),
             f"hand.{weapon_side}": Vector((sgn * 0.16, -0.92, 0.22)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.28, -0.52, 0.80)),
             f"upper_arm.{other}": Vector((-sgn * 0.60, -0.74, 0.16)),
             f"lower_arm.{other}": Vector((-sgn * 0.48, -0.85, 0.20)),
             f"hand.{other}": Vector((-sgn * 0.40, -0.90, 0.18)),
         }),
        # f29 (sprite f7): 施法攻击峰值 / peak follow-through hold
        (29, -0.004, 0.018 * sgn, -0.010, -11.0 * sgn,
         (11.0, 0.0, -11.0 * sgn), (5.0, 0.0, -9.0 * sgn), (-9.0, 0.0, 7.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.40, -0.78, 0.25)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.20, -0.91, 0.26)),
             f"hand.{weapon_side}": Vector((sgn * 0.12, -0.93, 0.24)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.25, -0.55, 0.79)),
             f"upper_arm.{other}": Vector((-sgn * 0.54, -0.78, 0.26)),
             f"lower_arm.{other}": Vector((-sgn * 0.42, -0.86, 0.28)),
             f"hand.{other}": Vector((-sgn * 0.34, -0.90, 0.26)),
         }),
        # f33 (sprite f8): 释放回弹 / recoil
        (33, -0.014, 0.006 * sgn, -0.008, -5.0 * sgn,
         (3.0, 0.0, -4.0 * sgn), (2.0, 0.0, -3.0 * sgn), (-3.0, 0.0, 2.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.46, -0.64, -0.35)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.24, -0.88, 0.35)),
             f"hand.{weapon_side}": Vector((sgn * 0.14, -0.94, 0.24)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.30, -0.38, 0.87)),
             f"upper_arm.{other}": Vector((-sgn * 0.68, -0.50, -0.45)),
             f"lower_arm.{other}": Vector((-sgn * 0.58, -0.74, 0.30)),
             f"hand.{other}": Vector((-sgn * 0.50, -0.82, 0.25)),
         }),
        # f37 (sprite f9): 收招 / recovery
        (37, -0.008, 0.002 * sgn, -0.002, -2.0 * sgn,
         (1.0, 0.0, -1.5 * sgn), (0.5, 0.0, -1.0 * sgn), (-1.0, 0.0, 1.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.49, -0.48, -0.65)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.27, -0.84, 0.45)),
             f"hand.{weapon_side}": Vector((sgn * 0.15, -0.95, 0.18)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.29, -0.14, 0.95)),
             f"upper_arm.{other}": Vector((-sgn * 0.74, -0.32, -0.56)),
             f"lower_arm.{other}": Vector((-sgn * 0.68, -0.64, 0.34)),
             f"hand.{other}": Vector((-sgn * 0.60, -0.76, 0.24)),
         }),
        # f41 (sprite f10): 归位缓冲 / settle to ready
        (41, -0.002, 0.0, 0.0, -0.5 * sgn,
         (0.3, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.50, -0.42, -0.74)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.82, 0.48)),
             f"hand.{weapon_side}": Vector((sgn * 0.15, -0.95, 0.15)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.28, -0.02, 0.96)),
             f"upper_arm.{other}": Vector((-sgn * 0.77, -0.24, -0.58)),
             f"lower_arm.{other}": Vector((-sgn * 0.71, -0.59, 0.35)),
             f"hand.{other}": Vector((-sgn * 0.64, -0.73, 0.22)),
         }),
        # f45 (sprite f11): 接近待机 / 98% settled
        (45, -0.001, 0.0, 0.0, 0.0,
         (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.50, -0.40, -0.76)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.82, 0.48)),
             f"hand.{weapon_side}": Vector((sgn * 0.15, -0.95, 0.15)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.28, 0.01, 0.96)),
             f"upper_arm.{other}": Vector((-sgn * 0.78, -0.22, -0.58)),
             f"lower_arm.{other}": Vector((-sgn * 0.72, -0.58, 0.35)),
             f"hand.{other}": Vector((-sgn * 0.65, -0.72, 0.22)),
         }),
    ]

    for f, dz, dx, dy, yaw, sp_rot, ch_rot, hd_rot, aims in cast_keys:
        reset_pose(arm_obj)
        apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, dy=dy, yaw_deg=yaw)
        _ground_hips_to_lowest_foot(arm_obj, bones, rest_foot_z)
        if "spine" in bones:
            for ax, ang in (((1, 0, 0), sp_rot[0]), ((0, 1, 0), sp_rot[1]), ((0, 0, 1), sp_rot[2])):
                rotate_bone_world(arm_obj, bones["spine"], ax, ang)
        if "chest" in bones:
            for ax, ang in (((1, 0, 0), ch_rot[0]), ((0, 1, 0), ch_rot[1]), ((0, 0, 1), ch_rot[2])):
                rotate_bone_world(arm_obj, bones["chest"], ax, ang)
        if "head" in bones:
            for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                rotate_bone_world(arm_obj, bones["head"], ax, ang)
        _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side)
        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def build_hit_react(
    arm_obj: bpy.types.Object,
    name: str = "Hit_React",
    frames: int = 24,
    weapon_side: str = "L",
    weapon_style: str = "staff",
) -> bpy.types.Action:
    """Create a 24-frame-cycle (1..25) Hit_React action with planted boots & readable 4-dir knockback."""
    bones = resolve_bones(arm_obj)
    body_ob = _find_body_mesh(arm_obj)
    rest_foot_z = _measure_rest_foot_z(arm_obj, bones)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Keyframes at [1, 4, 7, 10, 13, 16, 19, 22] match 8-frame sprite sampling; f25 returns to Idle_Ready f1
    if weapon_style == "greatsword":
        # Heavy shoulder-carried greatsword hit reaction: bent-elbow recoil, off-hand balance flare,
        # weighted settle back onto shoulder, cape/tabard follow-through, and exact mesh-floor grounding.
        hit_keys = [
            # f1 (sprite f0): instant flinch onset
            (1, -0.018, -0.006 * sgn, 0.020, 4.5 * sgn,
             (-7.0, -2.0 * sgn, 4.0 * sgn), (-5.0, 0.0, 3.0 * sgn), (-9.0, -4.0 * sgn, 4.0 * sgn),
             (7.0, 8.0, 10.0), -4.0, (sgn * 0.14, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.40, -0.68, -0.61)),
                 f"lower_arm.{weapon_side}": Vector((-sgn * 0.02, -0.66, 0.75)),
                 f"hand.{weapon_side}": Vector((0.0, -0.22, 0.98)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.18, 0.86, 0.48)),
                 f"upper_arm.{other}": Vector((-sgn * 0.72, -0.28, -0.63)),
                 f"lower_arm.{other}": Vector((-sgn * 0.58, -0.54, -0.61)),
                 f"hand.{other}": Vector((-sgn * 0.46, -0.62, -0.63)),
             }),
            # f4 (sprite f1): PEAK KNOCKBACK IMPACT
            (4, -0.044, -0.015 * sgn, 0.052, 9.5 * sgn,
             (-15.0, -5.0 * sgn, 8.0 * sgn), (-11.0, 0.0, 5.5 * sgn), (-17.0, -8.0 * sgn, 6.0 * sgn),
             (14.0, 18.0, 22.0), -10.0, (sgn * 0.24, 0.0, 0.97),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.48, -0.52, -0.71)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.12, -0.62, 0.78)),
                 f"hand.{weapon_side}": Vector((sgn * 0.12, -0.24, 0.96)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.30, 0.78, 0.55)),
                 f"upper_arm.{other}": Vector((-sgn * 0.86, -0.34, -0.38)),
                 f"lower_arm.{other}": Vector((-sgn * 0.64, -0.72, -0.26)),
                 f"hand.{other}": Vector((-sgn * 0.52, -0.80, -0.28)),
             }),
            # f7 (sprite f2): recoil overshoot / stagger hold
            (7, -0.050, -0.018 * sgn, 0.058, 10.5 * sgn,
             (-14.0, -5.5 * sgn, 9.0 * sgn), (-10.0, 0.0, 6.0 * sgn), (-19.0, -9.5 * sgn, 7.0 * sgn),
             (16.0, 22.0, 26.0), -11.0, (sgn * 0.26, 0.0, 0.96),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.50, -0.48, -0.72)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.16, -0.60, 0.78)),
                 f"hand.{weapon_side}": Vector((sgn * 0.15, -0.24, 0.96)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.34, 0.75, 0.57)),
                 f"upper_arm.{other}": Vector((-sgn * 0.88, -0.32, -0.34)),
                 f"lower_arm.{other}": Vector((-sgn * 0.60, -0.74, -0.30)),
                 f"hand.{other}": Vector((-sgn * 0.48, -0.82, -0.30)),
             }),
            # f10 (sprite f3): stagger catch balance
            (10, -0.036, -0.008 * sgn, 0.036, 5.5 * sgn,
             (-8.0, -2.5 * sgn, 5.0 * sgn), (-5.0, 0.0, 3.0 * sgn), (-10.0, -4.5 * sgn, 3.5 * sgn),
             (9.0, 12.0, 15.0), -6.0, (sgn * 0.16, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.42, -0.62, -0.66)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.04, -0.66, 0.75)),
                 f"hand.{weapon_side}": Vector((sgn * 0.04, -0.24, 0.97)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.22, 0.88, 0.42)),
                 f"upper_arm.{other}": Vector((-sgn * 0.74, -0.26, -0.62)),
                 f"lower_arm.{other}": Vector((-sgn * 0.52, -0.52, -0.68)),
                 f"hand.{other}": Vector((-sgn * 0.40, -0.58, -0.71)),
             }),
            # f13 (sprite f4): forward bracing recovery (blade settles heavily back onto shoulder)
            (13, -0.024, 0.004 * sgn, 0.016, -2.0 * sgn,
             (5.0, 1.0 * sgn, -2.0 * sgn), (3.0, 0.0, -1.0 * sgn), (4.0, 1.5 * sgn, -1.0 * sgn),
             (-2.0, 0.0, 2.0), -2.0, (sgn * 0.08, 0.0, 0.997),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.33, -0.77, -0.55)),
                 f"lower_arm.{weapon_side}": Vector((-sgn * 0.08, -0.74, 0.67)),
                 f"hand.{weapon_side}": Vector((-sgn * 0.06, -0.26, 0.96)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.08, 0.96, 0.25)),
                 f"upper_arm.{other}": Vector((-sgn * 0.60, -0.18, -0.78)),
                 f"lower_arm.{other}": Vector((-sgn * 0.40, -0.38, -0.83)),
                 f"hand.{other}": Vector((-sgn * 0.28, -0.44, -0.85)),
             }),
            # f16 (sprite f5): regaining guard
            (16, -0.012, 0.002 * sgn, 0.008, -1.0 * sgn,
             (2.0, 0.0, -1.0 * sgn), (1.0, 0.0, 0.0), (2.0, 0.5 * sgn, 0.0),
             (0.5, 1.0, 1.5), -1.0, (sgn * 0.08, 0.0, 0.997),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.35, -0.76, -0.55)),
                 f"lower_arm.{weapon_side}": Vector((-sgn * 0.07, -0.73, 0.68)),
                 f"hand.{weapon_side}": Vector((-sgn * 0.05, -0.25, 0.97)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.09, 0.95, 0.30)),
                 f"upper_arm.{other}": Vector((-sgn * 0.57, -0.15, -0.81)),
                 f"lower_arm.{other}": Vector((-sgn * 0.37, -0.30, -0.88)),
                 f"hand.{other}": Vector((-sgn * 0.25, -0.34, -0.91)),
             }),
            # f19 (sprite f6): settle
            (19, -0.005, 0.0, 0.002, 0.0,
             (0.8, 0.0, 0.0), (0.3, 0.0, 0.0), (0.8, 0.0, 0.0),
             (1.2, 1.0, 0.8), -1.0, (sgn * 0.08, 0.0, 0.997),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.75, -0.55)),
                 f"lower_arm.{weapon_side}": Vector((-sgn * 0.06, -0.72, 0.69)),
                 f"hand.{weapon_side}": Vector((-sgn * 0.05, -0.25, 0.97)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.10, 0.94, 0.32)),
                 f"upper_arm.{other}": Vector((-sgn * 0.56, -0.14, -0.82)),
                 f"lower_arm.{other}": Vector((-sgn * 0.36, -0.29, -0.89)),
                 f"hand.{other}": Vector((-sgn * 0.24, -0.33, -0.92)),
             }),
            # f22 (sprite f7): near-ready
            (22, -0.001, 0.0, 0.0, 0.0,
             (0.2, 0.0, 0.0), (0.0, 0.0, 0.0), (0.2, 0.0, 0.0),
             (1.5, 1.0, 0.8), -1.0, (sgn * 0.08, 0.0, 0.997),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.75, -0.55)),
                 f"lower_arm.{weapon_side}": Vector((-sgn * 0.06, -0.72, 0.69)),
                 f"hand.{weapon_side}": Vector((-sgn * 0.05, -0.25, 0.97)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.10, 0.94, 0.33)),
                 f"upper_arm.{other}": Vector((-sgn * 0.56, -0.14, -0.82)),
                 f"lower_arm.{other}": Vector((-sgn * 0.36, -0.28, -0.89)),
                 f"hand.{other}": Vector((-sgn * 0.24, -0.32, -0.92)),
             }),
        ]
        for f, dz, dx, dy, yaw, sp_rot, ch_rot, hd_rot, cape_x, tab_x, align_ref, aims in hit_keys:
            reset_pose(arm_obj)
            apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, dy=dy, yaw_deg=yaw)
            if f in (4, 7):
                pb_th_l = bones.get(f"thigh.{weapon_side}")
                pb_sh_l = bones.get(f"shin.{weapon_side}")
                pb_th_r = bones.get(f"thigh.{other}")
                pb_sh_r = bones.get(f"shin.{other}")
                if pb_th_l and pb_sh_l:
                    rotate_bone_world(arm_obj, pb_th_l, (1, 0, 0), -6.0)
                    rotate_bone_world(arm_obj, pb_sh_l, (1, 0, 0), 8.0)
                if pb_th_r and pb_sh_r:
                    rotate_bone_world(arm_obj, pb_th_r, (1, 0, 0), 5.0)
            if "spine" in bones:
                for ax, ang in (((1, 0, 0), sp_rot[0]), ((0, 1, 0), sp_rot[1]), ((0, 0, 1), sp_rot[2])):
                    rotate_bone_world(arm_obj, bones["spine"], ax, ang)
            if "chest" in bones:
                for ax, ang in (((1, 0, 0), ch_rot[0]), ((0, 1, 0), ch_rot[1]), ((0, 0, 1), ch_rot[2])):
                    rotate_bone_world(arm_obj, bones["chest"], ax, ang)
            if "head" in bones:
                for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                    rotate_bone_world(arm_obj, bones["head"], ax, ang)
            _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=align_ref)
            _pose_cloth_secondary(
                arm_obj,
                bones,
                cape_x=cape_x,
                cape_z=(-0.45 * yaw, -0.60 * yaw, -0.75 * yaw),
                tab_x=tab_x,
                tab_z=-0.20 * yaw,
            )
            if body_ob is not None:
                _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
            else:
                _ground_hips_to_lowest_foot(arm_obj, bones, rest_foot_z)
            _key_all_bones(arm_obj, f, bones.get("hips"))
    else:
        hit_align_ref = (sgn * 0.85, -0.53, 0.0) if weapon_style == "bow" else (1.0, 0.0, 0.0)
        hit_keys = [
            # f1: instant hit onset / flinch (immediate impact read on frame 0)
            (1, -0.018, -0.010 * sgn, 0.020, 5.0 * sgn,
             (-7.0, -2.0 * sgn, 5.0 * sgn), (-5.0, 0.0, 3.0 * sgn), (-9.0, -4.0 * sgn, 4.0 * sgn),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.64, -0.10, -0.68)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.48, -0.35, 0.68)),
                 f"hand.{weapon_side}": Vector((sgn * 0.36, -0.45, 0.65)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.36, 0.18, 0.91)),
                 f"upper_arm.{other}": Vector((-sgn * 0.74, -0.34, 0.02)),
                 f"lower_arm.{other}": Vector((-sgn * 0.56, -0.66, 0.44)),
                 f"hand.{other}": Vector((-sgn * 0.44, -0.76, 0.42)),
             }),
            # f4: PEAK KNOCKBACK IMPACT
            (4, -0.042, -0.020 * sgn, 0.052, 10.0 * sgn,
             (-15.0, -5.0 * sgn, 9.0 * sgn), (-11.0, 0.0, 6.0 * sgn), (-17.0, -9.0 * sgn, 7.0 * sgn),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.80, 0.28, -0.45)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.70, 0.22, 0.55)),
                 f"hand.{weapon_side}": Vector((sgn * 0.58, 0.18, 0.62)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.48, 0.38, 0.79)),
                 f"upper_arm.{other}": Vector((-sgn * 0.74, -0.36, 0.36)),
                 f"lower_arm.{other}": Vector((-sgn * 0.42, -0.68, 0.52)),
                 f"hand.{other}": Vector((-sgn * 0.26, -0.78, 0.50)),
             }),
            # f7: recoil overshoot / stagger hold
            (7, -0.048, -0.022 * sgn, 0.058, 11.0 * sgn,
             (-14.0, -6.0 * sgn, 10.0 * sgn), (-10.0, 0.0, 6.0 * sgn), (-20.0, -11.0 * sgn, 8.0 * sgn),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.82, 0.32, -0.38)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.72, 0.28, 0.52)),
                 f"hand.{weapon_side}": Vector((sgn * 0.60, 0.24, 0.58)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.50, 0.42, 0.75)),
                 f"upper_arm.{other}": Vector((-sgn * 0.72, -0.32, 0.42)),
                 f"lower_arm.{other}": Vector((-sgn * 0.38, -0.64, 0.56)),
                 f"hand.{other}": Vector((-sgn * 0.22, -0.74, 0.54)),
             }),
            # f10: stagger catch balance
            (10, -0.034, -0.010 * sgn, 0.038, 6.0 * sgn,
             (-9.0, -3.0 * sgn, 5.0 * sgn), (-6.0, 0.0, 3.0 * sgn), (-10.0, -5.0 * sgn, 4.0 * sgn),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.70, 0.08, -0.62)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.56, -0.22, 0.64)),
                 f"hand.{weapon_side}": Vector((sgn * 0.42, -0.36, 0.60)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.42, 0.26, 0.87)),
                 f"upper_arm.{other}": Vector((-sgn * 0.76, -0.30, 0.08)),
                 f"lower_arm.{other}": Vector((-sgn * 0.52, -0.66, 0.42)),
                 f"hand.{other}": Vector((-sgn * 0.40, -0.76, 0.40)),
             }),
            # f13: forward bracing recovery
            (13, -0.022, 0.005 * sgn, 0.018, -2.0 * sgn,
             (4.0, 1.0 * sgn, -2.0 * sgn), (2.0, 0.0, -1.0 * sgn), (5.0, 2.0 * sgn, -1.0 * sgn),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.58, -0.22, -0.74)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.38, -0.62, 0.56)),
                 f"hand.{weapon_side}": Vector((sgn * 0.24, -0.78, 0.38)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.35, 0.10, 0.93)),
                 f"upper_arm.{other}": Vector((-sgn * 0.76, -0.28, -0.38)),
                 f"lower_arm.{other}": Vector((-sgn * 0.64, -0.62, 0.36)),
                 f"hand.{other}": Vector((-sgn * 0.54, -0.74, 0.28)),
             }),
            # f16: regaining guard
            (16, -0.012, 0.002 * sgn, 0.008, -1.0 * sgn,
             (2.0, 0.0, -1.0 * sgn), (1.0, 0.0, 0.0), (2.0, 0.5 * sgn, 0.0),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.54, -0.32, -0.76)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.32, -0.76, 0.52)),
                 f"hand.{weapon_side}": Vector((sgn * 0.19, -0.90, 0.24)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.31, 0.05, 0.95)),
                 f"upper_arm.{other}": Vector((-sgn * 0.78, -0.25, -0.52)),
                 f"lower_arm.{other}": Vector((-sgn * 0.70, -0.60, 0.35)),
                 f"hand.{other}": Vector((-sgn * 0.62, -0.73, 0.24)),
             }),
            # f19: settle
            (19, -0.005, 0.0, 0.002, 0.0,
             (0.8, 0.0, 0.0), (0.3, 0.0, 0.0), (0.8, 0.0, 0.0),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.51, -0.38, -0.76)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.29, -0.81, 0.49)),
                 f"hand.{weapon_side}": Vector((sgn * 0.16, -0.94, 0.17)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.29, 0.03, 0.96)),
                 f"upper_arm.{other}": Vector((-sgn * 0.78, -0.23, -0.57)),
                 f"lower_arm.{other}": Vector((-sgn * 0.72, -0.58, 0.35)),
                 f"hand.{other}": Vector((-sgn * 0.65, -0.72, 0.22)),
             }),
            # f22: near-ready
            (22, -0.001, 0.0, 0.0, 0.0,
             (0.2, 0.0, 0.0), (0.0, 0.0, 0.0), (0.2, 0.0, 0.0),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.50, -0.40, -0.76)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.82, 0.48)),
                 f"hand.{weapon_side}": Vector((sgn * 0.15, -0.95, 0.15)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.28, 0.02, 0.96)),
                 f"upper_arm.{other}": Vector((-sgn * 0.78, -0.22, -0.58)),
                 f"lower_arm.{other}": Vector((-sgn * 0.72, -0.58, 0.35)),
                 f"hand.{other}": Vector((-sgn * 0.65, -0.72, 0.22)),
             }),
        ]

        for f, dz, dx, dy, yaw, sp_rot, ch_rot, hd_rot, aims in hit_keys:
            reset_pose(arm_obj)
            apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, dy=dy, yaw_deg=yaw)
            # Asymmetric leg brace on impact frames to emphasize knockback weight shift
            if f in (4, 7):
                pb_th_l = bones.get(f"thigh.{weapon_side}")
                pb_sh_l = bones.get(f"shin.{weapon_side}")
                pb_th_r = bones.get(f"thigh.{other}")
                pb_sh_r = bones.get(f"shin.{other}")
                if pb_th_l and pb_sh_l:
                    rotate_bone_world(arm_obj, pb_th_l, (1, 0, 0), -6.0)
                    rotate_bone_world(arm_obj, pb_sh_l, (1, 0, 0), 8.0)
                if pb_th_r and pb_sh_r:
                    rotate_bone_world(arm_obj, pb_th_r, (1, 0, 0), 5.0)
            _ground_hips_to_lowest_foot(arm_obj, bones, rest_foot_z)
            if "spine" in bones:
                for ax, ang in (((1, 0, 0), sp_rot[0]), ((0, 1, 0), sp_rot[1]), ((0, 0, 1), sp_rot[2])):
                    rotate_bone_world(arm_obj, bones["spine"], ax, ang)
            if "chest" in bones:
                for ax, ang in (((1, 0, 0), ch_rot[0]), ((0, 1, 0), ch_rot[1]), ((0, 0, 1), ch_rot[2])):
                    rotate_bone_world(arm_obj, bones["chest"], ax, ang)
            if "head" in bones:
                for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                    rotate_bone_world(arm_obj, bones["head"], ax, ang)
            _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=hit_align_ref)
            _key_all_bones(arm_obj, f, bones.get("hips"))

    # End frame returns to exact Idle_Ready frame 1
    _pose_idle_ready_frame(arm_obj, bones, 0.0, weapon_side=weapon_side, weapon_style=weapon_style)
    _key_all_bones(arm_obj, frames + 1, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def _find_body_mesh(arm_obj: bpy.types.Object) -> bpy.types.Object | None:
    return next(
        (
            o for o in bpy.data.objects
            if o.type == "MESH" and any(m.type == "ARMATURE" and m.object == arm_obj for m in o.modifiers)
        ),
        None,
    )


def _ground_hips_to_mesh_floor(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    body_ob: bpy.types.Object | None,
    floor_z: float = 0.0,
):
    """Shift Hips Z so the lowest evaluated body mesh vertex sits cleanly on floor_z."""
    pb_hips = bones.get("hips")
    if pb_hips is None or body_ob is None:
        return
    outline_md = body_ob.modifiers.get("NPR_Outline")
    was_vp = outline_md.show_viewport if outline_md is not None else False
    if outline_md is not None and was_vp:
        outline_md.show_viewport = False
    try:
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        ev = body_ob.evaluated_get(depsgraph)
        me = ev.to_mesh()
        mw = ev.matrix_world
        min_z = min((mw @ v.co).z for v in me.vertices) if len(me.vertices) else floor_z
        ev.to_mesh_clear()
        delta_z = floor_z - min_z
        rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
        pb_hips.location = pb_hips.location + (rest_rot_w.inverted() @ Vector((0.0, 0.0, delta_z)))
        bpy.context.view_layer.update()
    finally:
        if outline_md is not None and was_vp:
            outline_md.show_viewport = True


def build_death_fall(
    arm_obj: bpy.types.Object,
    name: str = "Death_Fall",
    frames: int = 32,
    weapon_side: str = "L",
    weapon_style: str = "staff",
) -> bpy.types.Action:
    """Create a 32-frame-cycle (1..33) Death_Fall action collapsing backward onto Z=0 and holding motionless."""
    bones = resolve_bones(arm_obj)
    body_ob = _find_body_mesh(arm_obj)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Keyframes at [1, 5, 9, 13, 17, 21, 25, 29] match 8-frame sprite sampling; f33 holds motionless on ground
    if weapon_style == "greatsword":
        # Heavy greatsword collapse: sword slides outward-left off shoulder and drops flat onto ground
        # beside the fallen knight (staying >= Z=0.02 and within the locked 80x80 walk viewport).
        gs_death_keys = [
            # (f, dx, dy, h_pitch, h_roll, h_yaw, th_d, sh_d, ft_d, sp_x, ch_x, hd_rot, cape_x, tab_x, align_ref, aims)
            # f1 (sprite f0): Fatal Stagger
            (1, -0.015 * sgn, 0.01, -10.0, -3.5 * sgn, 5.0 * sgn,
             -18.0, 32.0, -14.0, -9.0, -6.0, (-12.0, -6.0 * sgn, 4.0 * sgn),
             (6.0, 8.0, 10.0), -6.0, (sgn * 0.15, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.44, -0.62, -0.65)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.04, -0.66, 0.75)),
                 f"hand.{weapon_side}": Vector((sgn * 0.06, -0.22, 0.97)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.26, 0.87, 0.42)),
                 f"upper_arm.{other}": Vector((-sgn * 0.78, -0.28, -0.56)),
                 f"lower_arm.{other}": Vector((-sgn * 0.62, -0.56, -0.55)),
                 f"hand.{other}": Vector((-sgn * 0.50, -0.64, -0.58)),
             }),
            # f5 (sprite f1): Knees Buckle / Sword Slides Off Shoulder
            (5, -0.045 * sgn, -0.01, -26.0, -7.5 * sgn, 9.0 * sgn,
             -28.0, 50.0, -20.0, -12.0, -8.0, (-14.0, -8.0 * sgn, 5.0 * sgn),
             (12.0, 16.0, 20.0), -10.0, (sgn * 0.22, 0.0, 0.98),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.54, -0.44, -0.72)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.20, -0.60, 0.77)),
                 f"hand.{weapon_side}": Vector((sgn * 0.20, -0.32, 0.93)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.42, 0.82, 0.39)),
                 f"upper_arm.{other}": Vector((-sgn * 0.86, -0.28, -0.42)),
                 f"lower_arm.{other}": Vector((-sgn * 0.68, -0.68, -0.27)),
                 f"hand.{other}": Vector((-sgn * 0.56, -0.76, -0.33)),
             }),
            # f9 (sprite f2): Collapsing Backward (arm & blade lower alongside left torso toward floor)
            (9, -0.105 * sgn, -0.06, -46.0, -11.5 * sgn, 16.0 * sgn,
             -36.0, 56.0, -16.0, -10.0, -7.0, (-12.0, -8.5 * sgn, 5.0 * sgn),
             (10.0, 14.0, 16.0), -14.0, (sgn * 0.26, 0.0, 0.97),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.62, -0.18, -0.76)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.46, -0.50, 0.73)),
                 f"hand.{weapon_side}": Vector((sgn * 0.44, -0.38, 0.81)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.46, 0.80, 0.38)),
                 f"upper_arm.{other}": Vector((-sgn * 0.88, -0.18, -0.44)),
                 f"lower_arm.{other}": Vector((-sgn * 0.76, -0.58, -0.29)),
                 f"hand.{other}": Vector((-sgn * 0.66, -0.68, -0.32)),
             }),
            # f13 (sprite f3): Mid-Fall Tipping Over
            (13, -0.165 * sgn, -0.08, -64.0, -13.5 * sgn, 24.0 * sgn,
             -36.0, 54.0, -12.0, -7.0, -5.0, (-8.0, -7.5 * sgn, 4.0 * sgn),
             (8.0, 10.0, 12.0), -16.0, (sgn * 0.22, 0.0, 0.98),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.70, -0.02, -0.71)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.62, -0.44, 0.65)),
                 f"hand.{weapon_side}": Vector((sgn * 0.60, -0.32, 0.73)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.54, 0.81, 0.22)),
                 f"upper_arm.{other}": Vector((-sgn * 0.86, 0.12, -0.50)),
                 f"lower_arm.{other}": Vector((-sgn * 0.82, -0.32, -0.48)),
                 f"hand.{other}": Vector((-sgn * 0.76, -0.46, -0.46)),
             }),
            # f17 (sprite f4): Ground Impact / Thud (sword lands beside left hip/shoulder on floor)
            (17, -0.210 * sgn, -0.09, -76.0, -14.0 * sgn, 27.0 * sgn,
             -34.0, 50.0, -10.0, -5.0, -3.0, (-6.0, -6.5 * sgn, 3.0 * sgn),
             (6.0, 8.0, 8.0), -14.0, (sgn * 0.16, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.74, 0.04, -0.67)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.66, -0.50, 0.56)),
                 f"hand.{weapon_side}": Vector((sgn * 0.64, -0.42, 0.64)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.56, 0.83, 0.02)),
                 f"upper_arm.{other}": Vector((-sgn * 0.84, 0.32, -0.44)),
                 f"lower_arm.{other}": Vector((-sgn * 0.86, -0.16, -0.48)),
                 f"hand.{other}": Vector((-sgn * 0.82, -0.34, -0.46)),
             }),
            # f21 (sprite f5): Impact Bounce & Settle
            (21, -0.210 * sgn, -0.09, -79.0, -14.0 * sgn, 28.0 * sgn,
             -30.0, 44.0, -8.0, -3.0, -2.0, (-3.0, -5.0 * sgn, 2.0 * sgn),
             (5.0, 6.0, 6.0), -12.0, (sgn * 0.14, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.76, 0.06, -0.65)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.68, -0.52, 0.52)),
                 f"hand.{weapon_side}": Vector((sgn * 0.66, -0.46, 0.59)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.56, 0.83, -0.02)),
                 f"upper_arm.{other}": Vector((-sgn * 0.84, 0.36, -0.41)),
                 f"lower_arm.{other}": Vector((-sgn * 0.88, -0.12, -0.46)),
                 f"hand.{other}": Vector((-sgn * 0.84, -0.30, -0.45)),
             }),
            # f25 (sprite f6): Limp Collapse
            (25, -0.210 * sgn, -0.09, -80.0, -14.0 * sgn, 28.0 * sgn,
             -28.0, 42.0, -7.0, -2.0, -1.0, (-2.0, -4.0 * sgn, 1.0 * sgn),
             (5.0, 6.0, 6.0), -11.0, (sgn * 0.14, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.76, 0.06, -0.65)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.68, -0.54, 0.50)),
                 f"hand.{weapon_side}": Vector((sgn * 0.66, -0.48, 0.58)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.56, 0.83, -0.03)),
                 f"upper_arm.{other}": Vector((-sgn * 0.84, 0.38, -0.39)),
                 f"lower_arm.{other}": Vector((-sgn * 0.88, -0.10, -0.46)),
                 f"hand.{other}": Vector((-sgn * 0.84, -0.28, -0.46)),
             }),
            # f29 (sprite f7): Fallen Still on Ground
            (29, -0.210 * sgn, -0.09, -80.0, -14.0 * sgn, 28.0 * sgn,
             -28.0, 42.0, -7.0, -2.0, -1.0, (-2.0, -4.0 * sgn, 1.0 * sgn),
             (5.0, 6.0, 6.0), -11.0, (sgn * 0.14, 0.0, 0.99),
             {
                 f"upper_arm.{weapon_side}": Vector((sgn * 0.76, 0.06, -0.65)),
                 f"lower_arm.{weapon_side}": Vector((sgn * 0.68, -0.54, 0.50)),
                 f"hand.{weapon_side}": Vector((sgn * 0.66, -0.48, 0.58)),
                 f"weapon_socket.{weapon_side}": Vector((sgn * 0.56, 0.83, -0.03)),
                 f"upper_arm.{other}": Vector((-sgn * 0.84, 0.38, -0.39)),
                 f"lower_arm.{other}": Vector((-sgn * 0.88, -0.10, -0.46)),
                 f"hand.{other}": Vector((-sgn * 0.84, -0.28, -0.46)),
             }),
        ]
        last_pose = gs_death_keys[-1]
        gs_death_keys.append((frames + 1, *last_pose[1:]))

        for f, dx, dy, h_pitch, h_roll, h_yaw, th_d, sh_d, ft_d, sp_x, ch_x, hd_rot, cape_x, tab_x, align_ref, aims in gs_death_keys:
            reset_pose(arm_obj)
            pb_hips = bones.get("hips")
            if pb_hips is not None:
                rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
                pb_hips.location = rest_rot_w.inverted() @ Vector((dx, dy, 0.0))
                rotate_bone_world(arm_obj, pb_hips, (0, 0, 1), h_yaw)
                rotate_bone_world(arm_obj, pb_hips, (0, 1, 0), h_roll)
                rotate_bone_world(arm_obj, pb_hips, (1, 0, 0), h_pitch)
            for side in ("L", "R"):
                if f"thigh.{side}" in bones:
                    rotate_bone_world(arm_obj, bones[f"thigh.{side}"], (1, 0, 0), th_d)
                if f"shin.{side}" in bones:
                    rotate_bone_world(arm_obj, bones[f"shin.{side}"], (1, 0, 0), sh_d)
                if f"foot.{side}" in bones:
                    rotate_bone_world(arm_obj, bones[f"foot.{side}"], (1, 0, 0), ft_d)
            if "spine" in bones:
                rotate_bone_world(arm_obj, bones["spine"], (1, 0, 0), sp_x)
            if "chest" in bones:
                rotate_bone_world(arm_obj, bones["chest"], (1, 0, 0), ch_x)
            if "head" in bones:
                for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                    rotate_bone_world(arm_obj, bones["head"], ax, ang)
            _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=align_ref)
            _pose_cloth_secondary(arm_obj, bones, cape_x=cape_x, tab_x=tab_x)
            _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
            _key_all_bones(arm_obj, f, pb_hips)

        _set_bezier_auto_clamped(act)
        reset_pose(arm_obj)
        return act

    death_keys = [
        # (f, dx, dy, hips_pitch, hips_roll, hips_yaw, th_deg, sh_deg, ft_deg, sp_x, ch_x, hd_rot, aims)
        # f1 (sprite f0): Fatal Stagger
        (1, -0.005 * sgn, 0.00, -10.0, -4.0 * sgn, 6.0 * sgn,
         -18.0, 32.0, -14.0, -10.0, -7.0, (-12.0, -7.0 * sgn, 4.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.78, 0.22, -0.45)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.68, 0.16, 0.54)),
             f"hand.{weapon_side}": Vector((sgn * 0.56, 0.12, 0.60)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.48, 0.30, 0.82)),
             f"upper_arm.{other}": Vector((-sgn * 0.76, -0.32, 0.34)),
             f"lower_arm.{other}": Vector((-sgn * 0.46, -0.66, 0.48)),
             f"hand.{other}": Vector((-sgn * 0.30, -0.76, 0.48)),
         }),
        # f5 (sprite f1): Knees Buckle / Losing Balance
        (5, -0.015 * sgn, -0.07, -26.0, -8.0 * sgn, 8.0 * sgn,
         -28.0, 50.0, -20.0, -12.0, -9.0, (-15.0, -9.0 * sgn, 5.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.72, 0.16, -0.45)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.62, 0.05, 0.50)),
             f"hand.{weapon_side}": Vector((sgn * 0.50, -0.04, 0.56)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.40, -0.10, 0.91)),
             f"upper_arm.{other}": Vector((-sgn * 0.80, -0.25, 0.22)),
             f"lower_arm.{other}": Vector((-sgn * 0.58, -0.58, 0.35)),
             f"hand.{other}": Vector((-sgn * 0.44, -0.68, 0.35)),
         }),
        # f9 (sprite f2): Collapsing Backward (angled diagonally so silhouette reads clearly in all 4 dirs)
        (9, 0.010 * sgn, -0.14, -46.0, -12.0 * sgn, 16.0 * sgn,
         -36.0, 56.0, -16.0, -10.0, -7.0, (-12.0, -9.0 * sgn, 5.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.74, -0.10, -0.40)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.66, -0.40, 0.32)),
             f"hand.{weapon_side}": Vector((sgn * 0.56, -0.52, 0.32)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.44, -0.58, 0.68)),
             f"upper_arm.{other}": Vector((-sgn * 0.82, -0.10, 0.05)),
             f"lower_arm.{other}": Vector((-sgn * 0.68, -0.45, 0.18)),
             f"hand.{other}": Vector((-sgn * 0.56, -0.55, 0.18)),
         }),
        # f13 (sprite f3): Mid-Fall Tipping Over
        (13, 0.018 * sgn, -0.16, -64.0, -14.0 * sgn, 24.0 * sgn,
         -32.0, 48.0, -10.0, -7.0, -5.0, (-8.0, -8.0 * sgn, 4.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.78, -0.24, -0.34)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.70, -0.56, 0.10)),
             f"hand.{weapon_side}": Vector((sgn * 0.60, -0.66, 0.12)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.48, -0.76, 0.44)),
             f"upper_arm.{other}": Vector((-sgn * 0.84, -0.12, -0.12)),
             f"lower_arm.{other}": Vector((-sgn * 0.74, -0.46, 0.02)),
             f"hand.{other}": Vector((-sgn * 0.64, -0.58, 0.04)),
         }),
        # f17 (sprite f4): Ground Impact / Thud
        (17, 0.022 * sgn, -0.17, -76.0, -14.0 * sgn, 27.0 * sgn,
         -28.0, 42.0, -8.0, -5.0, -3.0, (-6.0, -7.0 * sgn, 3.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.82, -0.32, -0.22)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.74, -0.60, -0.06)),
             f"hand.{weapon_side}": Vector((sgn * 0.64, -0.70, -0.04)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.50, -0.83, 0.22)),
             f"upper_arm.{other}": Vector((-sgn * 0.86, -0.20, -0.16)),
             f"lower_arm.{other}": Vector((-sgn * 0.78, -0.52, -0.08)),
             f"hand.{other}": Vector((-sgn * 0.70, -0.64, -0.05)),
         }),
        # f21 (sprite f5): Impact Bounce & Settle
        (21, 0.022 * sgn, -0.17, -79.0, -14.0 * sgn, 28.0 * sgn,
         -24.0, 36.0, -6.0, -3.0, -2.0, (-3.0, -5.0 * sgn, 2.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.82, -0.35, -0.20)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.74, -0.62, -0.12)),
             f"hand.{weapon_side}": Vector((sgn * 0.64, -0.73, -0.08)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.50, -0.84, 0.16)),
             f"upper_arm.{other}": Vector((-sgn * 0.85, -0.24, -0.19)),
             f"lower_arm.{other}": Vector((-sgn * 0.78, -0.56, -0.13)),
             f"hand.{other}": Vector((-sgn * 0.70, -0.67, -0.10)),
         }),
        # f25 (sprite f6): Limp Collapse
        (25, 0.022 * sgn, -0.17, -80.0, -14.0 * sgn, 28.0 * sgn,
         -22.0, 34.0, -5.0, -2.0, -1.0, (-2.0, -4.0 * sgn, 1.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.82, -0.36, -0.19)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.74, -0.62, -0.14)),
             f"hand.{weapon_side}": Vector((sgn * 0.64, -0.74, -0.09)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.50, -0.84, 0.14)),
             f"upper_arm.{other}": Vector((-sgn * 0.85, -0.25, -0.20)),
             f"lower_arm.{other}": Vector((-sgn * 0.78, -0.58, -0.15)),
             f"hand.{other}": Vector((-sgn * 0.70, -0.68, -0.12)),
         }),
        # f29 (sprite f7): Fallen Still on Ground
        (29, 0.022 * sgn, -0.17, -80.0, -14.0 * sgn, 28.0 * sgn,
         -22.0, 34.0, -5.0, -2.0, -1.0, (-2.0, -4.0 * sgn, 1.0 * sgn),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.82, -0.36, -0.19)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.74, -0.62, -0.14)),
             f"hand.{weapon_side}": Vector((sgn * 0.64, -0.74, -0.09)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.50, -0.84, 0.14)),
             f"upper_arm.{other}": Vector((-sgn * 0.85, -0.25, -0.20)),
             f"lower_arm.{other}": Vector((-sgn * 0.78, -0.58, -0.15)),
             f"hand.{other}": Vector((-sgn * 0.70, -0.68, -0.12)),
         }),
    ]
    # f33 duplicates f29 so the fallen character remains motionless at end of clip
    last_pose = death_keys[-1]
    death_keys.append((frames + 1, *last_pose[1:]))

    death_align_ref = (sgn * 0.85, -0.53, 0.0) if weapon_style == "bow" else (1.0, 0.0, 0.0)
    for f, dx, dy, h_pitch, h_roll, h_yaw, th_d, sh_d, ft_d, sp_x, ch_x, hd_rot, aims in death_keys:
        reset_pose(arm_obj)
        pb_hips = bones.get("hips")
        if pb_hips is not None:
            rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
            pb_hips.location = rest_rot_w.inverted() @ Vector((dx, dy, 0.0))
            rotate_bone_world(arm_obj, pb_hips, (0, 0, 1), h_yaw)
            rotate_bone_world(arm_obj, pb_hips, (0, 1, 0), h_roll)
            rotate_bone_world(arm_obj, pb_hips, (1, 0, 0), h_pitch)
        for side in ("L", "R"):
            if f"thigh.{side}" in bones:
                rotate_bone_world(arm_obj, bones[f"thigh.{side}"], (1, 0, 0), th_d)
            if f"shin.{side}" in bones:
                rotate_bone_world(arm_obj, bones[f"shin.{side}"], (1, 0, 0), sh_d)
            if f"foot.{side}" in bones:
                rotate_bone_world(arm_obj, bones[f"foot.{side}"], (1, 0, 0), ft_d)
        if "spine" in bones:
            rotate_bone_world(arm_obj, bones["spine"], (1, 0, 0), sp_x)
        if "chest" in bones:
            rotate_bone_world(arm_obj, bones["chest"], (1, 0, 0), ch_x)
        if "head" in bones:
            for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                rotate_bone_world(arm_obj, bones["head"], ax, ang)
        _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=death_align_ref)
        _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
        _key_all_bones(arm_obj, f, pb_hips)

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def _pose_walk_frame(
    arm_obj: bpy.types.Object,
    bones: dict[str, bpy.types.PoseBone],
    phase: float,
    rest_foot_z: float,
    weapon_side: str = "L",
    with_weapon: bool = True,
    weapon_style: str = "staff",
    body_ob: bpy.types.Object | None = None,
):
    """Apply seamless cyclic walk pose for phase in [0, 2*pi]."""
    reset_pose(arm_obj)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    is_gs = weapon_style == "greatsword"
    is_bow = weapon_style == "bow"

    # 1. Pelvis lateral shift, twist & list
    pb_hips = bones.get("hips")
    if pb_hips:
        dx = (0.014 if is_gs else 0.013) * math.sin(phase)
        rest_rot_w = (arm_obj.matrix_world.to_3x3() @ pb_hips.bone.matrix_local.to_3x3()).normalized()
        pb_hips.location = rest_rot_w.inverted() @ Vector((dx, 0.0, 0.0))
        rotate_bone_world(arm_obj, pb_hips, (0, 0, 1), (7.5 if is_gs else (7.0 if is_bow else 6.5)) * math.sin(phase))
        rotate_bone_world(arm_obj, pb_hips, (0, 1, 0), (3.5 if is_gs else (3.0 if is_bow else 2.8)) * math.sin(phase))

    # 2. Legs (L at phase, R at phase + pi)
    for side, phi in (("L", phase), ("R", phase + math.pi)):
        pb_th = bones.get(f"thigh.{side}")
        pb_sh = bones.get(f"shin.{side}")
        pb_ft = bones.get(f"foot.{side}")
        if is_gs:
            thigh_deg = -28.0 * math.sin(phi)
            shin_deg = 6.0 + 42.0 * (max(0.0, math.cos(phi)) ** 1.15) + 8.0 * max(0.0, math.sin(phi - 0.35))
            foot_deg = -(thigh_deg + shin_deg) * 0.65 - 10.0 * max(0.0, math.sin(phi)) + 14.0 * max(0.0, -math.sin(phi))
        elif is_bow:
            thigh_deg = -26.5 * math.sin(phi)
            shin_deg = 5.0 + 38.0 * (max(0.0, math.cos(phi)) ** 1.15) + 7.5 * max(0.0, math.sin(phi - 0.38))
            foot_deg = -(thigh_deg + shin_deg) * 0.64 - 9.5 * max(0.0, math.sin(phi)) + 13.5 * max(0.0, -math.sin(phi))
        else:
            thigh_deg = -25.0 * math.sin(phi)
            shin_deg = 5.0 + 34.0 * (max(0.0, math.cos(phi)) ** 1.15) + 6.0 * max(0.0, math.sin(phi - 0.4))
            foot_deg = -(thigh_deg + shin_deg) * 0.62 - 9.0 * max(0.0, math.sin(phi)) + 13.0 * max(0.0, -math.sin(phi))
        if pb_th:
            rotate_bone_world(arm_obj, pb_th, (1, 0, 0), thigh_deg)
        if pb_sh:
            rotate_bone_world(arm_obj, pb_sh, (1, 0, 0), shin_deg)
        if pb_ft:
            rotate_bone_world(arm_obj, pb_ft, (1, 0, 0), foot_deg)

    # 3. Torso forward lean & contrapposto counter-rotation
    if "spine" in bones:
        rotate_bone_world(arm_obj, bones["spine"], (1, 0, 0), 5.5 if is_gs else (4.5 if is_bow else 4.0))
        rotate_bone_world(arm_obj, bones["spine"], (0, 0, 1), (-5.5 if (is_gs or is_bow) else -5.0) * math.sin(phase))
        rotate_bone_world(arm_obj, bones["spine"], (0, 1, 0), (-2.5 if is_gs else -2.0) * math.sin(phase))
    if "chest" in bones:
        rotate_bone_world(arm_obj, bones["chest"], (1, 0, 0), 2.5 if is_gs else (2.2 if is_bow else 2.0))
        rotate_bone_world(arm_obj, bones["chest"], (0, 0, 1), (-4.5 if is_gs else -4.0) * math.sin(phase))

    # 4. Head counter-stabilization + double-bounce bob
    if "head" in bones:
        if is_gs:
            rotate_bone_world(arm_obj, bones["head"], (1, 0, 0), -6.5 + 1.8 * math.sin(2.0 * phase - 0.6))
            rotate_bone_world(arm_obj, bones["head"], (0, 1, 0), -2.0 * math.sin(phase - 0.45))
            rotate_bone_world(arm_obj, bones["head"], (0, 0, 1), 2.0 * math.sin(phase - 0.45))
        elif is_bow:
            rotate_bone_world(arm_obj, bones["head"], (1, 0, 0), -5.2 + 2.4 * math.sin(2.0 * phase - 0.6))
            rotate_bone_world(arm_obj, bones["head"], (0, 1, 0), -2.4 * math.sin(phase - 0.45))
            rotate_bone_world(arm_obj, bones["head"], (0, 0, 1), 2.2 * math.sin(phase - 0.45))
        else:
            rotate_bone_world(arm_obj, bones["head"], (1, 0, 0), -4.8 + 2.6 * math.sin(2.0 * phase - 0.6))
            rotate_bone_world(arm_obj, bones["head"], (0, 1, 0), -2.8 * math.sin(phase - 0.45))
            rotate_bone_world(arm_obj, bones["head"], (0, 0, 1), 2.2 * math.sin(phase - 0.45))

    # 5. Arms & optional weapon
    if with_weapon:
        aim_map, align_ref = get_ready_arm_aims(weapon_side=weapon_side, weapon_style=weapon_style)
        if is_gs:
            aim_map[f"upper_arm.{other}"] = Vector((-sgn * 0.62, -0.14, -0.77))
        elif is_bow:
            aim_map[f"upper_arm.{other}"] = Vector((-sgn * 0.56, -0.16, -0.81))
            aim_map[f"lower_arm.{other}"] = Vector((-sgn * 0.50, -0.34, -0.80))
            aim_map[f"hand.{other}"] = Vector((-sgn * 0.44, -0.40, -0.80))
        else:
            aim_map[f"upper_arm.{other}"] = Vector((-sgn * 0.58, -0.18, -0.80))
            aim_map[f"lower_arm.{other}"] = Vector((-sgn * 0.52, -0.35, -0.78))
            aim_map[f"hand.{other}"] = Vector((-sgn * 0.48, -0.40, -0.78))
        for role, vec in aim_map.items():
            if role.startswith("weapon_socket."):
                continue
            if role in bones:
                aim_bone_world(arm_obj, bones[role], vec)

        # Free arm swings opposite its same-side leg
        arm_sign = 1.0 if other == "R" else -1.0
        swing = arm_sign * math.sin(phase)
        if f"upper_arm.{other}" in bones:
            rotate_bone_world(arm_obj, bones[f"upper_arm.{other}"], (1, 0, 0), (-26.0 if (is_gs or is_bow) else -23.0) * swing)
        if f"lower_arm.{other}" in bones:
            la_base = -16.0 if is_gs else (-15.0 if is_bow else -14.0)
            la_amp = -14.0 if is_gs else (-13.0 if is_bow else -12.0)
            rotate_bone_world(arm_obj, bones[f"lower_arm.{other}"], (1, 0, 0), la_base + la_amp * max(0.0, swing))

        # Weapon arm gentle counter-swing keeping weapon natural and clear of head/torso
        if f"upper_arm.{weapon_side}" in bones:
            w_amp = 3.5 if is_gs else (9.0 if is_bow else 10.0)
            rotate_bone_world(arm_obj, bones[f"upper_arm.{weapon_side}"], (1, 0, 0), w_amp * arm_sign * math.sin(phase))
        if is_bow and f"lower_arm.{weapon_side}" in bones:
            rotate_bone_world(arm_obj, bones[f"lower_arm.{weapon_side}"], (1, 0, 0), -5.0 * arm_sign * math.sin(phase - 0.35))
        sock_pb = bones.get(f"weapon_socket.{weapon_side}")
        if sock_pb:
            ws_dir = aim_map[f"weapon_socket.{weapon_side}"].copy()
            if is_gs:
                ws_dir.z += 0.032 * math.sin(2.0 * phase - 0.65)
                ws_dir.y += 0.025 * arm_sign * math.sin(phase - 0.3)
            elif is_bow:
                ws_dir.y += 0.045 * arm_sign * math.sin(phase - 0.25)
                ws_dir.z += 0.020 * math.sin(2.0 * phase - 0.60)
            else:
                ws_dir.y += 0.08 * arm_sign * math.sin(phase)
            aim_bone_world(arm_obj, sock_pb, ws_dir)
            align_weapon_socket_forward(arm_obj, sock_pb, ref_axis=align_ref)
    else:
        for side, s, phi in (("L", 1.0, phase + math.pi), ("R", -1.0, phase)):
            for role, vec in (
                (f"upper_arm.{side}", Vector((s * (0.62 if is_gs else 0.58), -0.18, -0.78))),
                (f"lower_arm.{side}", Vector((s * 0.52, -0.35, -0.78))),
                (f"hand.{side}", Vector((s * 0.48, -0.40, -0.78))),
            ):
                if role in bones:
                    aim_bone_world(arm_obj, bones[role], vec)
            sw = math.sin(phi)
            if f"upper_arm.{side}" in bones:
                rotate_bone_world(arm_obj, bones[f"upper_arm.{side}"], (1, 0, 0), (-26.0 if is_gs else -23.0) * sw)
            if f"lower_arm.{side}" in bones:
                la_base = -16.0 if is_gs else -14.0
                la_amp = -14.0 if is_gs else -12.0
                rotate_bone_world(arm_obj, bones[f"lower_arm.{side}"], (1, 0, 0), la_base + la_amp * max(0.0, sw))

    # 6. Secondary cloth motion (phase-lagged billowing & knee clearance)
    _pose_cloth_secondary(
        arm_obj,
        bones,
        cape_x=(
            8.0 + 3.5 * math.sin(2.0 * phase - 0.4),
            4.5 + 4.5 * math.sin(2.0 * phase - 1.0),
            3.0 + 6.0 * math.sin(2.0 * phase - 1.6),
        ),
        cape_y=(
            2.5 * math.sin(phase - 0.3),
            3.5 * math.sin(phase - 0.8),
            4.5 * math.sin(phase - 1.3),
        ),
        cape_z=(-3.0 * math.sin(phase - 0.3), 0.0, 0.0),
        tab_x=-7.0 - 12.0 * (math.sin(phase) ** 2),
        tab_z=5.0 * math.sin(phase),
    )

    # 7. Auto-ground Hips Z so actual boot mesh bottom never sinks below or floats above Z=0
    if body_ob is not None:
        _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
    else:
        _ground_hips_to_lowest_foot(arm_obj, bones, rest_foot_z)


def build_walk_cycle(
    arm_obj: bpy.types.Object,
    name: str = "Walk_Ready",
    frames: int = 48,
    step: int = 3,
    weapon_side: str = "L",
    with_weapon: bool = True,
    weapon_style: str = "staff",
) -> bpy.types.Action:
    """Create a seamless 48-frame @ 30fps walk-cycle action with planted stance boots."""
    bones = resolve_bones(arm_obj)
    body_ob = _find_body_mesh(arm_obj)
    reset_pose(arm_obj)
    rest_zs = []
    for side in ("L", "R"):
        pb_f = bones.get(f"foot.{side}")
        if pb_f:
            rest_zs.extend([(arm_obj.matrix_world @ pb_f.head).z, (arm_obj.matrix_world @ pb_f.tail).z])
    rest_foot_z = min(rest_zs) if rest_zs else 0.02

    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    sample_frames = list(range(1, frames + 1, step))
    if sample_frames[-1] != frames + 1:
        sample_frames.append(frames + 1)

    for f in sample_frames:
        phase = 2.0 * math.pi * float(f - 1) / float(frames)
        _pose_walk_frame(
            arm_obj, bones, phase, rest_foot_z,
            weapon_side=weapon_side, with_weapon=with_weapon, weapon_style=weapon_style,
            body_ob=body_ob,
        )
        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def push_actions_to_nla(arm_obj: bpy.types.Object, actions: list[bpy.types.Action]):
    """Push actions onto NLA tracks (muted) so glTF exports all clips cleanly while leaving actions[0] active."""
    arm_obj.animation_data_create()
    for tr in list(arm_obj.animation_data.nla_tracks):
        arm_obj.animation_data.nla_tracks.remove(tr)
    for act in actions:
        tr = arm_obj.animation_data.nla_tracks.new()
        tr.name = act.name
        start = int(act.frame_range[0]) if act.frame_range[1] > act.frame_range[0] else 1
        tr.strips.new(act.name, start, act)
        tr.mute = True
    if actions:
        arm_obj.animation_data.action = actions[0]


def build_greatsword_slash(
    arm_obj: bpy.types.Object,
    name: str = "Attack_Slash",
    frames: int = 48,
    weapon_side: str = "L",
) -> bpy.types.Action:
    """Create a 48-frame-cycle (1..49) heavy two-handed bent-elbow horizontal waist-twist diagonal cleave/sweep returning to shoulder-rest."""
    bones = resolve_bones(arm_obj)
    body_ob = _find_body_mesh(arm_obj)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Frame 1 & Frame 49: exact Idle_Ready frame 1 (shoulder-rest greatsword)
    for f in (1, frames + 1):
        _pose_idle_ready_frame(arm_obj, bones, 0.0, weapon_side=weapon_side, weapon_style="greatsword")
        _key_all_bones(arm_obj, f, bones.get("hips"))

    # (frame, dz, dx, dy, hips_x, yaw, sp_rot, ch_rot, hd_rot, leg_l_th_sh, leg_r_th_sh, align_ref, aims)
    # Bent-elbow + horizontal waist-twist (~130 deg left->right) heavy Modao diagonal cleave/sweep:
    # - Windup coils left (hips +22, spine +26, chest +18, head counter-locks eyes forward -50 deg).
    # - Hips unwind first at f16, snapping torso & bent-elbow blade across front into right follow-through (-24/-26/-20).
    slash_keys = [
        # f5: 沉腰左拧起手 (dip knees, start coiling hips/torso left while keeping eyes forward)
        (5, -0.024, 0.006 * sgn, 0.010, 2.0, 12.0 * sgn,
         (4.0, -1.5 * sgn, 10.0 * sgn), (2.0, -0.5 * sgn, 6.0 * sgn), (-3.0, 1.5 * sgn, -18.0 * sgn),
         (-12.0, 22.0), (-10.0, 18.0), (sgn * 0.15, 0.0, 0.99),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.42, -0.64, -0.64)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.06, -0.72, 0.69)),
             f"hand.{weapon_side}": Vector((sgn * 0.06, -0.24, 0.97)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.24, 0.95, 0.20)),
             f"upper_arm.{other}": Vector((-sgn * 0.34, -0.46, -0.82)),
             f"lower_arm.{other}": Vector((sgn * 0.28, -0.80, 0.53)),
             f"hand.{other}": Vector((sgn * 0.38, -0.70, 0.60)),
         }),
        # f9: 深蹲左拧蓄力 (deeper horizontal coil left, right hand guides hilt near chest)
        (9, -0.044, 0.012 * sgn, 0.024, 5.0, 18.0 * sgn,
         (7.0, -3.0 * sgn, 18.0 * sgn), (4.0, -1.5 * sgn, 12.0 * sgn), (-6.0, 3.0 * sgn, -34.0 * sgn),
         (-20.0, 34.0), (-16.0, 28.0), (sgn * 0.25, 0.0, 0.97),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.52, -0.50, -0.69)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.16, -0.68, 0.72)),
             f"hand.{weapon_side}": Vector((sgn * 0.14, -0.22, 0.97)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.42, 0.90, 0.08)),
             f"upper_arm.{other}": Vector((-sgn * 0.24, -0.56, -0.79)),
             f"lower_arm.{other}": Vector((sgn * 0.34, -0.76, 0.55)),
             f"hand.{other}": Vector((sgn * 0.44, -0.64, 0.63)),
         }),
        # f13: 左蓄力顶点 / Peak Left Waist Coil (+66 deg total yaw, head counter-locked forward)
        (13, -0.054, 0.016 * sgn, 0.036, 7.0, 22.0 * sgn,
         (10.0, -4.0 * sgn, 26.0 * sgn), (6.0, -2.0 * sgn, 18.0 * sgn), (-9.0, 4.0 * sgn, -50.0 * sgn),
         (-24.0, 40.0), (-18.0, 32.0), (sgn * 0.35, 0.0, 0.94),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.60, -0.38, -0.70)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.26, -0.64, 0.72)),
             f"hand.{weapon_side}": Vector((sgn * 0.24, -0.20, 0.95)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.56, 0.83, 0.04)),
             f"upper_arm.{other}": Vector((-sgn * 0.18, -0.58, -0.79)),
             f"lower_arm.{other}": Vector((sgn * 0.38, -0.72, 0.58)),
             f"hand.{other}": Vector((sgn * 0.48, -0.58, 0.66)),
         }),
        # f16: 髋先甩出带肩起斩 / Hip-First Unwind & Outer-Shoulder Diagonal Launch
        (16, -0.042, 0.008 * sgn, -0.012, 10.0, 2.0 * sgn,
         (16.0, -1.0 * sgn, 10.0 * sgn), (10.0, 0.0, 6.0 * sgn), (-14.0, 0.0, -14.0 * sgn),
         (-16.0, 28.0), (-20.0, 34.0), (sgn * 0.42, 0.0, 0.91),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.58, -0.48, -0.66)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.34, -0.90, 0.27)),
             f"hand.{weapon_side}": Vector((sgn * 0.28, -0.84, 0.46)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.88, 0.22, 0.42)),
             f"upper_arm.{other}": Vector((-sgn * 0.20, -0.58, -0.79)),
             f"lower_arm.{other}": Vector((sgn * 0.22, -0.90, 0.37)),
             f"hand.{other}": Vector((sgn * 0.28, -0.84, 0.47)),
         }),
        # f18: 腰背向右急甩斜扫 / Mid-Sweep Right Across Front (bent elbows, tilted cutting plane)
        (18, -0.052, -0.006 * sgn, -0.044, 13.0, -10.0 * sgn,
         (22.0, 2.0 * sgn, -10.0 * sgn), (14.0, 1.0 * sgn, -6.0 * sgn), (-18.0, -2.0 * sgn, 20.0 * sgn),
         (-16.0, 28.0), (-22.0, 38.0), (sgn * 0.62, 0.0, 0.78),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.32, -0.48, -0.82)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.06, -0.99, -0.10)),
             f"hand.{weapon_side}": Vector((-sgn * 0.08, -0.98, -0.16)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.38, -0.91, 0.16)),
             f"upper_arm.{other}": Vector((-sgn * 0.38, -0.42, -0.82)),
             f"lower_arm.{other}": Vector((sgn * 0.02, -0.99, -0.10)),
             f"hand.{other}": Vector((sgn * 0.04, -0.98, -0.16)),
         }),
        # f21: 右转斜劈截杀 / IMPACT — Full Right Waist Twist Follow-Through (-64 deg total yaw)
        (21, -0.064, -0.014 * sgn, -0.058, 14.0, -22.0 * sgn,
         (24.0, 3.0 * sgn, -24.0 * sgn), (16.0, 2.0 * sgn, -18.0 * sgn), (-22.0, -3.0 * sgn, 48.0 * sgn),
         (-14.0, 26.0), (-24.0, 42.0), (sgn * 0.68, 0.0, 0.73),
         {
             f"upper_arm.{weapon_side}": Vector((-sgn * 0.10, -0.45, -0.89)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.80, -0.58, -0.14)),
             f"hand.{weapon_side}": Vector((-sgn * 0.84, -0.52, -0.14)),
             f"weapon_socket.{weapon_side}": Vector((-sgn * 0.82, -0.57, -0.05)),
             f"upper_arm.{other}": Vector((-sgn * 0.54, 0.20, -0.82)),
             f"lower_arm.{other}": Vector((-sgn * 0.72, -0.68, -0.14)),
             f"hand.{other}": Vector((-sgn * 0.78, -0.61, -0.14)),
         }),
        # f25: 拧腰随挥重停 / Heavy Follow-Through Hold
        (25, -0.068, -0.016 * sgn, -0.060, 15.0, -24.0 * sgn,
         (25.0, 3.0 * sgn, -26.0 * sgn), (17.0, 2.0 * sgn, -20.0 * sgn), (-23.0, -3.0 * sgn, 52.0 * sgn),
         (-14.0, 26.0), (-26.0, 44.0), (sgn * 0.68, 0.0, 0.73),
         {
             f"upper_arm.{weapon_side}": Vector((-sgn * 0.14, -0.42, -0.90)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.84, -0.52, -0.14)),
             f"hand.{weapon_side}": Vector((-sgn * 0.88, -0.45, -0.14)),
             f"weapon_socket.{weapon_side}": Vector((-sgn * 0.90, -0.43, -0.06)),
             f"upper_arm.{other}": Vector((-sgn * 0.56, 0.24, -0.79)),
             f"lower_arm.{other}": Vector((-sgn * 0.76, -0.63, -0.14)),
             f"hand.{other}": Vector((-sgn * 0.82, -0.55, -0.14)),
         }),
        # f29: 腰部回正低拖过腹 / Waist Unwinds Back Across Front, Low Drag
        (29, -0.052, -0.004 * sgn, -0.042, 11.0, -6.0 * sgn,
         (18.0, 1.0 * sgn, -6.0 * sgn), (12.0, 0.0, -4.0 * sgn), (-15.0, -1.0 * sgn, 12.0 * sgn),
         (-14.0, 24.0), (-20.0, 34.0), (sgn * 0.42, 0.0, 0.91),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.26, -0.48, -0.84)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.10, -0.96, 0.26)),
             f"hand.{weapon_side}": Vector((-sgn * 0.10, -0.94, 0.32)),
             f"weapon_socket.{weapon_side}": Vector((-sgn * 0.18, -0.97, 0.16)),
             f"upper_arm.{other}": Vector((-sgn * 0.38, -0.44, -0.81)),
             f"lower_arm.{other}": Vector((sgn * 0.06, -0.94, 0.34)),
             f"hand.{other}": Vector((sgn * 0.12, -0.92, 0.37)),
         }),
        # f33: 低弧拉回左侧 / Swing Across to Front-Left Low
        (33, -0.038, 0.004 * sgn, -0.024, 7.0, 10.0 * sgn,
         (10.0, -1.0 * sgn, 10.0 * sgn), (7.0, 0.0, 6.0 * sgn), (-8.0, 1.0 * sgn, -18.0 * sgn),
         (-12.0, 20.0), (-14.0, 24.0), (sgn * 0.30, 0.0, 0.95),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.48, -0.52, -0.71)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.84, 0.46)),
             f"hand.{weapon_side}": Vector((sgn * 0.24, -0.80, 0.55)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.68, -0.68, 0.27)),
             f"upper_arm.{other}": Vector((-sgn * 0.44, -0.36, -0.82)),
             f"lower_arm.{other}": Vector((-sgn * 0.12, -0.78, 0.61)),
             f"hand.{other}": Vector((-sgn * 0.04, -0.76, 0.65)),
         }),
        # f36: 左体侧上甩回肩 / Outer Left Side-Arc Up to Shoulder
        (36, -0.024, 0.006 * sgn, -0.010, 3.0, 16.0 * sgn,
         (4.0, -1.0 * sgn, 10.0 * sgn), (3.0, 0.0, 6.0 * sgn), (-3.0, 1.0 * sgn, -22.0 * sgn),
         (-8.0, 14.0), (-10.0, 18.0), (sgn * 0.18, 0.0, 0.98),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.56, -0.52, -0.64)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.20, -0.58, 0.79)),
             f"hand.{weapon_side}": Vector((sgn * 0.16, -0.22, 0.96)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.78, 0.48, 0.40)),
             f"upper_arm.{other}": Vector((-sgn * 0.54, -0.26, -0.80)),
             f"lower_arm.{other}": Vector((-sgn * 0.34, -0.40, -0.85)),
             f"hand.{other}": Vector((-sgn * 0.24, -0.42, -0.88)),
         }),
        # f39: 贴肩回落 / Slide Onto Left Shoulder
        (39, -0.012, 0.002 * sgn, -0.003, 1.0, 6.0 * sgn,
         (1.0, 0.0, 4.0 * sgn), (1.0, 0.0, 2.0 * sgn), (-1.0, 0.0, -8.0 * sgn),
         (-4.0, 8.0), (-4.0, 8.0), (sgn * 0.10, 0.0, 0.995),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.38, -0.72, -0.58)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.06, -0.68, 0.73)),
             f"hand.{weapon_side}": Vector((sgn * 0.04, -0.20, 0.98)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.30, 0.89, 0.34)),
             f"upper_arm.{other}": Vector((-sgn * 0.56, -0.16, -0.81)),
             f"lower_arm.{other}": Vector((-sgn * 0.36, -0.30, -0.88)),
             f"hand.{other}": Vector((-sgn * 0.24, -0.34, -0.91)),
         }),
        # f43: 重落肩沉 / Weighted Shoulder Thud
        (43, -0.014, 0.0, 0.0, 1.0, 0.0,
         (2.0, 0.0, 0.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0),
         (-4.0, 8.0), (-4.0, 8.0), (sgn * 0.08, 0.0, 0.997),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.34, -0.76, -0.55)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.04, -0.71, 0.70)),
             f"hand.{weapon_side}": Vector((-sgn * 0.03, -0.23, 0.97)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.11, 0.93, 0.35)),
             f"upper_arm.{other}": Vector((-sgn * 0.56, -0.14, -0.82)),
             f"lower_arm.{other}": Vector((-sgn * 0.36, -0.28, -0.89)),
             f"hand.{other}": Vector((-sgn * 0.24, -0.32, -0.92)),
         }),
        # f46: 98% 归位 (frame 49 exact Idle_Ready frame 1)
        (46, -0.002, 0.0, 0.0, 0.0, 0.0,
         (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0),
         (0.0, 0.0), (0.0, 0.0), (sgn * 0.08, 0.0, 0.997),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.75, -0.55)),
             f"lower_arm.{weapon_side}": Vector((-sgn * 0.06, -0.72, 0.69)),
             f"hand.{weapon_side}": Vector((-sgn * 0.05, -0.25, 0.97)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.10, 0.94, 0.34)),
             f"upper_arm.{other}": Vector((-sgn * 0.56, -0.14, -0.82)),
             f"lower_arm.{other}": Vector((-sgn * 0.36, -0.28, -0.89)),
             f"hand.{other}": Vector((-sgn * 0.24, -0.32, -0.92)),
         }),
    ]

    for f, dz, dx, dy, hips_x, yaw, sp_rot, ch_rot, hd_rot, leg_l, leg_r, align_ref, aims in slash_keys:
        reset_pose(arm_obj)
        apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, dy=dy, yaw_deg=yaw)
        if "hips" in bones and abs(hips_x) > 1e-4:
            rotate_bone_world(arm_obj, bones["hips"], (1, 0, 0), hips_x)
        for side, (th_d, sh_d) in ((weapon_side, leg_l), (other, leg_r)):
            pb_th = bones.get(f"thigh.{side}")
            pb_sh = bones.get(f"shin.{side}")
            pb_ft = bones.get(f"foot.{side}")
            if pb_th and abs(th_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_th, (1, 0, 0), th_d)
            if pb_sh and abs(sh_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_sh, (1, 0, 0), sh_d)
            if pb_ft and abs(th_d + sh_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_ft, (1, 0, 0), -(th_d + sh_d) * 0.5)
        if "spine" in bones:
            for ax, ang in (((1, 0, 0), sp_rot[0]), ((0, 1, 0), sp_rot[1]), ((0, 0, 1), sp_rot[2])):
                rotate_bone_world(arm_obj, bones["spine"], ax, ang)
        if "chest" in bones:
            for ax, ang in (((1, 0, 0), ch_rot[0]), ((0, 1, 0), ch_rot[1]), ((0, 0, 1), ch_rot[2])):
                rotate_bone_world(arm_obj, bones["chest"], ax, ang)
        if "head" in bones:
            for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                rotate_bone_world(arm_obj, bones["head"], ax, ang)
        _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=align_ref)
        squat_t = max(0.0, min(1.0, abs(dz) / 0.068))
        _pose_cloth_secondary(
            arm_obj,
            bones,
            cape_x=(2.0 + 5.0 * squat_t, 2.0 + 4.0 * squat_t, 1.0 + 3.0 * squat_t),
            cape_z=(-0.20 * yaw, -0.15 * yaw, -0.10 * yaw),
            tab_x=-10.0 * squat_t,
            tab_z=-0.12 * yaw,
        )
        _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def build_bow_attack(
    arm_obj: bpy.types.Object,
    name: str = "Attack_Shot",
    frames: int = 48,
    weapon_side: str = "L",
) -> bpy.types.Action:
    """Create a 48-frame-cycle (1..49) Bow Attack action: stance coil -> nock/draw -> cheek anchor hold -> release recoil -> recovery."""
    bones = resolve_bones(arm_obj)
    body_ob = _find_body_mesh(arm_obj)
    sgn = 1.0 if weapon_side == "L" else -1.0
    other = "R" if weapon_side == "L" else "L"
    act = _new_clean_action(name)
    arm_obj.animation_data_create()
    arm_obj.animation_data.action = act

    # Frame 1 & Frame 49: exact Idle_Ready frame 1 (bow carry)
    for f in (1, frames + 1):
        _pose_idle_ready_frame(arm_obj, bones, 0.0, weapon_side=weapon_side, weapon_style="bow")
        _key_all_bones(arm_obj, f, bones.get("hips"))

    # (frame, dz, dx, dy, hips_x, yaw, sp_rot, ch_rot, nk_yaw, hd_rot, leg_l_th_sh, leg_r_th_sh, align_ref, aims)
    # Monster Hunter / Elden Ring Bow Charge-Shot biomechanics:
    # - Bladed side-on posture (-56 deg total torso yaw) + forward lean over front knee as draw tension builds
    # - Neck+head counter-rotate +56 deg keeping eyes locked on target (-Y)
    # - f5: Lunge onset & cross-reach onto bowstring to nock
    # - f9..f17: Bow arm extends stable & straight forward; draw elbow drives high & far back (-X, +Y, +Z)
    # - f21..f25: Crisp release snap-back at jaw/shoulder height (staying below ear, never waving above head)
    bow_keys = [
        # f5 (sprite 1): Lunge Onset & Cross-Reach to Nock on Bowstring
        (5, -0.024, -0.008 * sgn, -0.012, 3.5, -16.0 * sgn,
         (5.0, 1.5 * sgn, -9.0 * sgn), (2.5, 0.5 * sgn, -6.0 * sgn), 11.0 * sgn, (-4.0, -1.0 * sgn, 20.0 * sgn),
         (-22.0, 34.0), (12.0, 8.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.34, -0.80, -0.48)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.24, -0.95, 0.18)),
             f"hand.{weapon_side}": Vector((sgn * 0.22, -0.96, 0.16)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.18, 0.96)),
             f"upper_arm.{other}": Vector((sgn * 0.08, -0.82, -0.56)),
             f"lower_arm.{other}": Vector((sgn * 0.62, -0.76, 0.18)),
             f"hand.{other}": Vector((sgn * 0.48, -0.86, 0.18)),
         }),
        # f9 (sprite 2): Half Draw / Leaning Into Charge
        (9, -0.042, -0.014 * sgn, -0.024, 6.0, -23.0 * sgn,
         (7.0, 2.0 * sgn, -13.0 * sgn), (3.5, 1.0 * sgn, -9.0 * sgn), 16.0 * sgn, (-6.0, -1.5 * sgn, 29.0 * sgn),
         (-32.0, 46.0), (20.0, 10.0), (sgn * 0.86, -0.51, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.32, -0.93, -0.16)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.28, -0.96, 0.08)),
             f"hand.{weapon_side}": Vector((sgn * 0.25, -0.96, 0.08)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.16, -0.10, 0.98)),
             f"upper_arm.{other}": Vector((-sgn * 0.84, 0.22, 0.18)),
             f"lower_arm.{other}": Vector((sgn * 0.50, -0.85, 0.16)),
             f"hand.{other}": Vector((sgn * 0.38, -0.91, 0.14)),
         }),
        # f13 (sprite 3): 3/4 Draw (Bladed Posture + Forward Lean)
        (13, -0.054, -0.018 * sgn, -0.032, 7.5, -26.0 * sgn,
         (8.5, 2.5 * sgn, -15.0 * sgn), (4.0, 1.0 * sgn, -11.0 * sgn), 18.5 * sgn, (-7.5, -2.0 * sgn, 33.5 * sgn),
         (-36.0, 52.0), (24.0, 12.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.34, -0.94, -0.02)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.30, -0.95, 0.06)),
             f"hand.{weapon_side}": Vector((sgn * 0.26, -0.96, 0.06)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.16, -0.06, 0.99)),
             f"upper_arm.{other}": Vector((-sgn * 0.86, 0.40, 0.32)),
             f"lower_arm.{other}": Vector((sgn * 0.44, -0.88, 0.15)),
             f"hand.{other}": Vector((sgn * 0.32, -0.94, 0.12)),
         }),
        # f17 (sprite 4): FULL DRAW PEAK & AIM HOLD (Max Bladed Lean + High Rear Draw Elbow)
        (17, -0.058, -0.020 * sgn, -0.036, 8.0, -28.0 * sgn,
         (9.5, 2.5 * sgn, -16.0 * sgn), (4.0, 1.0 * sgn, -12.0 * sgn), 20.0 * sgn, (-8.5, -2.0 * sgn, 36.0 * sgn),
         (-38.0, 54.0), (26.0, 12.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.33, -0.94, 0.02)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.30, -0.95, 0.05)),
             f"hand.{weapon_side}": Vector((sgn * 0.26, -0.96, 0.06)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.16, -0.04, 0.99)),
             f"upper_arm.{other}": Vector((-sgn * 0.82, 0.46, 0.34)),
             f"lower_arm.{other}": Vector((sgn * 0.40, -0.90, 0.14)),
             f"hand.{other}": Vector((sgn * 0.28, -0.95, 0.10)),
         }),
        # f21 (sprite 5): CRISP RELEASE SNAP (Bow Kicks Slightly Up, Draw Hand Snaps Back at Shoulder/Jaw Level)
        (21, -0.042, -0.012 * sgn, -0.024, 5.0, -21.0 * sgn,
         (6.0, 1.5 * sgn, -12.0 * sgn), (2.5, 0.5 * sgn, -8.0 * sgn), 14.5 * sgn, (-5.5, -1.5 * sgn, 26.5 * sgn),
         (-30.0, 44.0), (20.0, 10.0), (sgn * 0.86, -0.51, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.34, -0.92, 0.18)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.30, -0.89, 0.34)),
             f"hand.{weapon_side}": Vector((sgn * 0.26, -0.87, 0.40)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.28, 0.94)),
             f"upper_arm.{other}": Vector((-sgn * 0.76, 0.64, 0.08)),
             f"lower_arm.{other}": Vector((-sgn * 0.18, 0.92, 0.34)),
             f"hand.{other}": Vector((-sgn * 0.18, 0.94, 0.30)),
         }),
        # f25 (sprite 6): Post-Shot Ready Follow-Through
        (25, -0.042, -0.010 * sgn, -0.020, 4.5, -18.0 * sgn,
         (5.0, 1.0 * sgn, -10.0 * sgn), (2.0, 0.5 * sgn, -6.0 * sgn), 12.0 * sgn, (-4.5, -1.0 * sgn, 22.0 * sgn),
         (-26.0, 38.0), (16.0, 9.0), (sgn * 0.86, -0.51, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.92, 0.10)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.30, -0.92, 0.24)),
             f"hand.{weapon_side}": Vector((sgn * 0.26, -0.92, 0.26)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.18, -0.22, 0.96)),
             f"upper_arm.{other}": Vector((-sgn * 0.74, 0.58, -0.34)),
             f"lower_arm.{other}": Vector((-sgn * 0.32, 0.84, 0.44)),
             f"hand.{other}": Vector((-sgn * 0.32, 0.86, 0.40)),
         }),
        # f29 (sprite 7): Recoil Settle & Step Back
        (29, -0.026, -0.006 * sgn, -0.012, 2.5, -10.0 * sgn,
         (3.5, 0.5 * sgn, -5.0 * sgn), (1.5, 0.0, -3.0 * sgn), 6.0 * sgn, (-3.0, -0.5 * sgn, 11.0 * sgn),
         (-16.0, 26.0), (8.0, 6.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.36, -0.84, -0.40)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.20, -0.96, 0.20)),
             f"hand.{weapon_side}": Vector((sgn * 0.18, -0.96, 0.20)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.18, -0.24, 0.95)),
             f"upper_arm.{other}": Vector((-sgn * 0.72, 0.24, -0.65)),
             f"lower_arm.{other}": Vector((-sgn * 0.62, -0.32, 0.38)),
             f"hand.{other}": Vector((-sgn * 0.58, -0.36, 0.36)),
         }),
        # f33 (sprite 8): Lowering Bow & Relaxing Draw Arm
        (33, -0.014, -0.003 * sgn, -0.005, 1.0, -5.0 * sgn,
         (2.0, 0.0, -2.5 * sgn), (0.8, 0.0, -1.5 * sgn), 3.0 * sgn, (-1.5, 0.0, 5.5 * sgn),
         (-9.0, 15.0), (4.0, 3.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.40, -0.70, -0.58)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.16, -0.96, 0.22)),
             f"hand.{weapon_side}": Vector((sgn * 0.14, -0.97, 0.21)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.19, -0.26, 0.95)),
             f"upper_arm.{other}": Vector((-sgn * 0.64, -0.04, -0.77)),
             f"lower_arm.{other}": Vector((-sgn * 0.56, -0.36, -0.55)),
             f"hand.{other}": Vector((-sgn * 0.50, -0.42, -0.60)),
         }),
        # f37 (sprite 9): Recovery
        (37, -0.006, 0.0, -0.001, 0.5, -2.0 * sgn,
         (0.8, 0.0, -1.0 * sgn), (0.4, 0.0, -0.5 * sgn), 1.2 * sgn, (-0.5, 0.0, 2.2 * sgn),
         (-4.0, 7.0), (1.5, 1.5), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.43, -0.60, -0.68)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.13, -0.96, 0.23)),
             f"hand.{weapon_side}": Vector((sgn * 0.11, -0.97, 0.21)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.27, 0.94)),
             f"upper_arm.{other}": Vector((-sgn * 0.60, -0.14, -0.79)),
             f"lower_arm.{other}": Vector((-sgn * 0.52, -0.37, -0.74)),
             f"hand.{other}": Vector((-sgn * 0.46, -0.43, -0.76)),
         }),
        # f41 (sprite 10): Settle to Ready
        (41, -0.002, 0.0, 0.0, 0.0, -0.4 * sgn,
         (0.2, 0.0, 0.0), (0.0, 0.0, 0.0), 0.2 * sgn, (-0.2, 0.0, 0.5 * sgn),
         (-1.0, 2.0), (0.0, 0.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.44, -0.57, -0.69)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.12, -0.96, 0.24)),
             f"hand.{weapon_side}": Vector((sgn * 0.10, -0.97, 0.22)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.28, 0.94)),
             f"upper_arm.{other}": Vector((-sgn * 0.58, -0.16, -0.80)),
             f"lower_arm.{other}": Vector((-sgn * 0.50, -0.36, -0.78)),
             f"hand.{other}": Vector((-sgn * 0.44, -0.42, -0.79)),
         }),
        # f45 (sprite 11): 98% settled
        (45, -0.001, 0.0, 0.0, 0.0, 0.0,
         (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 0.0, (0.0, 0.0, 0.0),
         (0.0, 0.0), (0.0, 0.0), (sgn * 0.85, -0.53, 0.0),
         {
             f"upper_arm.{weapon_side}": Vector((sgn * 0.44, -0.56, -0.70)),
             f"lower_arm.{weapon_side}": Vector((sgn * 0.12, -0.96, 0.24)),
             f"hand.{weapon_side}": Vector((sgn * 0.10, -0.97, 0.22)),
             f"weapon_socket.{weapon_side}": Vector((sgn * 0.20, -0.28, 0.94)),
             f"upper_arm.{other}": Vector((-sgn * 0.58, -0.16, -0.80)),
             f"lower_arm.{other}": Vector((-sgn * 0.50, -0.36, -0.78)),
             f"hand.{other}": Vector((-sgn * 0.44, -0.42, -0.79)),
         }),
    ]

    for f, dz, dx, dy, hips_x, yaw, sp_rot, ch_rot, nk_yaw, hd_rot, leg_l, leg_r, align_ref, aims in bow_keys:
        reset_pose(arm_obj)
        apply_hips_bob_grounded(arm_obj, bones, dz=dz, dx=dx, dy=dy, yaw_deg=yaw)
        if "hips" in bones and abs(hips_x) > 1e-4:
            rotate_bone_world(arm_obj, bones["hips"], (1, 0, 0), hips_x)
        for side, (th_d, sh_d) in ((weapon_side, leg_l), (other, leg_r)):
            pb_th = bones.get(f"thigh.{side}")
            pb_sh = bones.get(f"shin.{side}")
            pb_ft = bones.get(f"foot.{side}")
            if pb_th and abs(th_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_th, (1, 0, 0), th_d)
            if pb_sh and abs(sh_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_sh, (1, 0, 0), sh_d)
            if pb_ft and abs(th_d + sh_d) > 1e-4:
                rotate_bone_world(arm_obj, pb_ft, (1, 0, 0), -(th_d + sh_d) * 0.55)
        if "spine" in bones:
            for ax, ang in (((1, 0, 0), sp_rot[0]), ((0, 1, 0), sp_rot[1]), ((0, 0, 1), sp_rot[2])):
                rotate_bone_world(arm_obj, bones["spine"], ax, ang)
        if "chest" in bones:
            for ax, ang in (((1, 0, 0), ch_rot[0]), ((0, 1, 0), ch_rot[1]), ((0, 0, 1), ch_rot[2])):
                rotate_bone_world(arm_obj, bones["chest"], ax, ang)
        if "neck" in bones and abs(nk_yaw) > 1e-4:
            rotate_bone_world(arm_obj, bones["neck"], (0, 0, 1), nk_yaw)
        if "head" in bones:
            for ax, ang in (((1, 0, 0), hd_rot[0]), ((0, 1, 0), hd_rot[1]), ((0, 0, 1), hd_rot[2])):
                rotate_bone_world(arm_obj, bones["head"], ax, ang)
        _pose_arm_aims(arm_obj, bones, aims, weapon_side=weapon_side, align_ref_axis=align_ref)
        squat_t = max(0.0, min(1.0, abs(dz) / 0.040))
        recoil_flap = 8.0 if f == 21 else (4.0 if f == 25 else 0.0)
        _pose_cloth_secondary(
            arm_obj,
            bones,
            cape_x=(2.0 + 4.0 * squat_t + recoil_flap * 0.5, 2.0 + 4.0 * squat_t + recoil_flap, 1.5 + 3.5 * squat_t + recoil_flap),
            cape_z=(-0.20 * yaw, -0.15 * yaw, -0.10 * yaw),
            tab_x=-8.0 * squat_t - recoil_flap * 0.4,
            tab_z=-0.12 * yaw,
        )
        _ground_hips_to_mesh_floor(arm_obj, bones, body_ob, floor_z=0.0)
        _key_all_bones(arm_obj, f, bones.get("hips"))

    _set_bezier_auto_clamped(act)
    reset_pose(arm_obj)
    return act


def create_standard_animations(
    arm_obj: bpy.types.Object,
    weapon_side: str = "L",
    weapon_style: str = "staff",
) -> list[bpy.types.Action]:
    """Generate Idle_Ready, Idle_Unarmed, Walk_Ready, Walk_Unarmed, Cast_Spell/Attack_Slash, Hit_React, Death_Fall and push NLA."""
    act_ready = build_idle_ready(arm_obj, name="Idle_Ready", frames=60, step=3, weapon_side=weapon_side, weapon_style=weapon_style)
    act_unarmed = build_idle_unarmed(arm_obj, name="Idle_Unarmed", frames=60, step=3)
    act_walk = build_walk_cycle(arm_obj, name="Walk_Ready", frames=48, step=3, weapon_side=weapon_side, with_weapon=True, weapon_style=weapon_style)
    act_walk_unarmed = build_walk_cycle(arm_obj, name="Walk_Unarmed", frames=48, step=3, weapon_side=weapon_side, with_weapon=False)
    if weapon_style == "greatsword":
        act_atk = build_greatsword_slash(arm_obj, name="Attack_Slash", frames=48, weapon_side=weapon_side)
    elif weapon_style == "bow":
        act_atk = build_bow_attack(arm_obj, name="Attack_Shot", frames=48, weapon_side=weapon_side)
    else:
        act_atk = build_cast_spell(arm_obj, name="Cast_Spell", frames=48, weapon_side=weapon_side)
    act_hit = build_hit_react(arm_obj, name="Hit_React", frames=24, weapon_side=weapon_side, weapon_style=weapon_style)
    act_death = build_death_fall(arm_obj, name="Death_Fall", frames=32, weapon_side=weapon_side, weapon_style=weapon_style)
    acts = [act_ready, act_unarmed, act_walk, act_walk_unarmed, act_atk, act_hit, act_death]
    push_actions_to_nla(arm_obj, acts)

    sc = bpy.context.scene
    sc.render.fps = 30
    sc.frame_start = 1
    sc.frame_end = 60
    sc.frame_set(1)
    bpy.context.view_layer.update()
    print(f"ANIMATIONS_CREATED actions={[a.name for a in acts]} fps=30 range=1..60", flush=True)
    return acts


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
    im = bpy.data.images.new("TmpIdleSheet", width=w, height=h, alpha=True)
    im.pixels.foreach_set(flipped.ravel())
    im.filepath_raw = out_path
    im.file_format = "PNG"
    im.save()
    bpy.data.images.remove(im)


def render_idle_preview(
    arm_obj: bpy.types.Object,
    body_ob: bpy.types.Object | None,
    render_dir: str,
    action_name: str = "Idle_Ready",
    strip_frames: tuple[int, ...] = (1, 9, 17, 25, 33, 41, 49, 57),
    gif_frames_dir: str | None = None,
    gif_count: int = 20,
    center_z: float = 0.65,
    cam_dist: float = 3.05,
    cam_dvec: tuple[float, float, float] = (0.36, -0.93, 0.14),
):
    """Render an 8-frame contact sheet (`idle_strip.png`), optional GIF frame sequence, and measure foot Z."""
    os.makedirs(render_dir, exist_ok=True)
    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE"
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    sc.eevee.taa_render_samples = 16
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"

    cam = sc.camera
    created_cam = False
    if cam is None:
        cam_d = bpy.data.cameras.new("Idle_Cam")
        cam_d.lens = 55.0
        cam = bpy.data.objects.new("Idle_Cam", cam_d)
        sc.collection.objects.link(cam)
        sc.camera = cam
        created_cam = True

    saved_pos, saved_rot = cam.location.copy(), cam.rotation_euler.copy()
    saved_rx, saved_ry = r.resolution_x, r.resolution_y
    saved_act = arm_obj.animation_data.action if arm_obj.animation_data else None
    saved_frame = sc.frame_current

    if arm_obj.animation_data and action_name in bpy.data.actions:
        arm_obj.animation_data.action = bpy.data.actions[action_name]

    dvec = Vector(cam_dvec).normalized()
    cam.location = Vector((0.04, 0.0, center_z)) + dvec * cam_dist
    cam.rotation_euler = (-dvec).to_track_quat("-Z", "Y").to_euler()

    # Check foot Z across sampled strip frames using evaluated mesh
    depsgraph = bpy.context.evaluated_depsgraph_get()
    foot_zs = []
    cell = 512
    r.resolution_x = cell
    r.resolution_y = cell
    r.resolution_percentage = 100

    panel_imgs = []
    tmp_dir = gif_frames_dir or os.path.join(render_dir, "_tmp_idle")
    os.makedirs(tmp_dir, exist_ok=True)

    for idx, f in enumerate(strip_frames):
        sc.frame_set(f)
        bpy.context.view_layer.update()
        if body_ob is not None:
            ev = body_ob.evaluated_get(depsgraph)
            me_ev = ev.to_mesh()
            zvals = [ (ev.matrix_world @ v.co).z for v in me_ev.vertices ]
            if zvals:
                foot_zs.append(min(zvals))
            ev.to_mesh_clear()
        fp = os.path.join(tmp_dir, f"strip_{idx:02d}.png")
        r.filepath = fp
        bpy.ops.render.render(write_still=True)
        panel_imgs.append(_load_rgba_top_down(fp))
        if gif_frames_dir is None:
            try:
                os.remove(fp)
            except OSError:
                pass

    sheet = np.ones((cell * 2, cell * 4, 4), dtype=np.float32)
    for idx, img in enumerate(panel_imgs):
        rr, cc = idx // 4, idx % 4
        sheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = img
    strip_out = os.path.join(render_dir, "idle_strip.png")
    _save_top_down_png(sheet, strip_out)
    print(f"IDLE_STRIP_SAVED path={strip_out}", flush=True)

    if foot_zs:
        print(f"IDLE_FOOT_Z min={min(foot_zs):.4f} max={max(foot_zs):.4f}", flush=True)

    if gif_frames_dir is not None:
        r.resolution_x = 480
        r.resolution_y = 480
        for gi in range(gif_count):
            f = 1 + int(round(gi * 60.0 / gif_count))
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(gif_frames_dir, f"gif_{gi:03d}.png")
            bpy.ops.render.render(write_still=True)
        print(f"IDLE_GIF_FRAMES_SAVED dir={gif_frames_dir} count={gif_count}", flush=True)

    if gif_frames_dir is None:
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass

    sc.frame_set(saved_frame)
    if arm_obj.animation_data:
        arm_obj.animation_data.action = saved_act
    if created_cam:
        sc.camera = None
        bpy.data.objects.remove(cam, do_unlink=True)
    else:
        cam.location = saved_pos
        cam.rotation_euler = saved_rot
    r.resolution_x, r.resolution_y = saved_rx, saved_ry


def render_attack_preview(
    arm_obj: bpy.types.Object,
    body_ob: bpy.types.Object | None,
    weapon_ob: bpy.types.Object | None,
    render_dir: str,
    action_name: str = "Attack_Slash",
    cycle_frames: int = 48,
    center_z: float = 0.62,
    center_y: float = -0.25,
    cam_dist: float = 4.15,
    cam_dvec: tuple[float, float, float] = (-0.72, -0.68, 0.16),
    gif_frames_dir: str | None = None,
    gif_count: int = 24,
):
    """Render 12-beat attack strip (`attack_strip.png`), 2x2 key-angle sheet, and GIF frames, measuring foot/sword Z."""
    os.makedirs(render_dir, exist_ok=True)
    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE"
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    sc.eevee.taa_render_samples = 16
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"

    cam = sc.camera
    saved_pos, saved_rot = cam.location.copy(), cam.rotation_euler.copy()
    saved_rx, saved_ry = r.resolution_x, r.resolution_y
    saved_act = arm_obj.animation_data.action if arm_obj.animation_data else None
    saved_frame = sc.frame_current

    if arm_obj.animation_data and action_name in bpy.data.actions:
        arm_obj.animation_data.action = bpy.data.actions[action_name]

    depsgraph = bpy.context.evaluated_depsgraph_get()
    foot_zs, sword_zs = [], []
    cell = 512
    r.resolution_x = cell
    r.resolution_y = cell
    r.resolution_percentage = 100

    dvec = Vector(cam_dvec).normalized()
    center = Vector((0.0, center_y, center_z + 0.05))
    cam.location = center + dvec * cam_dist
    cam.rotation_euler = (-dvec).to_track_quat("-Z", "Y").to_euler()

    strip_frames = [1, 5, 9, 13, 17, 21, 25, 29, 33, 37, 41, 45]
    tmp_dir = os.path.join(render_dir, "_tmp_attack")
    os.makedirs(tmp_dir, exist_ok=True)
    panel_imgs = []

    for idx, f in enumerate(strip_frames):
        sc.frame_set(f)
        bpy.context.view_layer.update()
        if body_ob is not None:
            ev = body_ob.evaluated_get(depsgraph)
            me_ev = ev.to_mesh()
            zv = [(ev.matrix_world @ v.co).z for v in me_ev.vertices]
            if zv:
                foot_zs.append(min(zv))
            ev.to_mesh_clear()
        if weapon_ob is not None:
            ev_w = weapon_ob.evaluated_get(depsgraph)
            me_w = ev_w.to_mesh()
            zw = [(ev_w.matrix_world @ v.co).z for v in me_w.vertices]
            if zw:
                sword_zs.append(min(zw))
            ev_w.to_mesh_clear()
        fp = os.path.join(tmp_dir, f"atk_{idx:02d}.png")
        r.filepath = fp
        bpy.ops.render.render(write_still=True)
        panel_imgs.append(_load_rgba_top_down(fp))
        try:
            os.remove(fp)
        except OSError:
            pass

    sheet = np.ones((cell * 3, cell * 4, 4), dtype=np.float32)
    for idx, img in enumerate(panel_imgs):
        rr, cc = idx // 4, idx % 4
        sheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = img
    strip_out = os.path.join(render_dir, "attack_strip.png")
    _save_top_down_png(sheet, strip_out)
    print(f"ATTACK_STRIP_SAVED path={strip_out}", flush=True)
    if foot_zs:
        print(f"ATTACK_FOOT_Z min={min(foot_zs):.4f} max={max(foot_zs):.4f}", flush=True)
    if sword_zs:
        print(f"ATTACK_SWORD_Z min={min(sword_zs):.4f}", flush=True)

    # 2x2 Key Angle Check (Wind-up f13 Front/Side + Impact f21 Front/Side)
    key_panels = []
    for kf, dv in (
        (13, Vector((0.0, -1.0, 0.12))),
        (13, Vector((1.0, 0.0, 0.12))),
        (21, Vector((0.0, -1.0, 0.12))),
        (21, Vector((1.0, 0.0, 0.12))),
    ):
        sc.frame_set(kf)
        dv_n = dv.normalized()
        cam.location = center + dv_n * cam_dist
        cam.rotation_euler = (-dv_n).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        kp = os.path.join(tmp_dir, f"key_{kf}.png")
        r.filepath = kp
        bpy.ops.render.render(write_still=True)
        key_panels.append(_load_rgba_top_down(kp))
        try:
            os.remove(kp)
        except OSError:
            pass
    ksheet = np.ones((cell * 2, cell * 2, 4), dtype=np.float32)
    for idx, img in enumerate(key_panels):
        rr, cc = idx // 2, idx % 2
        ksheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = img
    key_out = os.path.join(render_dir, "attack_key_angles.png")
    _save_top_down_png(ksheet, key_out)
    print(f"ATTACK_KEY_ANGLES_SAVED path={key_out}", flush=True)

    if gif_frames_dir is not None:
        os.makedirs(gif_frames_dir, exist_ok=True)
        cam.location = center + dvec * cam_dist
        cam.rotation_euler = (-dvec).to_track_quat("-Z", "Y").to_euler()
        r.resolution_x = 480
        r.resolution_y = 480
        for gi in range(gif_count):
            f = 1 + int(round(gi * float(cycle_frames) / float(gif_count)))
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(gif_frames_dir, f"gif_{gi:03d}.png")
            bpy.ops.render.render(write_still=True)
        print(f"ATTACK_GIF_FRAMES_SAVED dir={gif_frames_dir} count={gif_count}", flush=True)

    try:
        os.rmdir(tmp_dir)
    except OSError:
        pass

    sc.frame_set(saved_frame)
    if arm_obj.animation_data:
        arm_obj.animation_data.action = saved_act
    cam.location = saved_pos
    cam.rotation_euler = saved_rot
    r.resolution_x, r.resolution_y = saved_rx, saved_ry


def render_walk_preview(
    arm_obj: bpy.types.Object,
    body_ob: bpy.types.Object | None,
    weapon_ob: bpy.types.Object | None,
    render_dir: str,
    action_name: str = "Walk_Ready",
    cycle_frames: int = 48,
    center_z: float = 0.62,
    cam_dist: float = 4.05,
    cam_dvec: tuple[float, float, float] = (-0.72, -0.68, 0.16),
    gif_frames_dir: str | None = None,
    gif_count: int = 24,
):
    """Render 8-frame walk strip (`walk_strip.png`), 2x2 key-angle sheet (`walk_key_angles.png`), and optional GIF frames."""
    os.makedirs(render_dir, exist_ok=True)
    sc = bpy.context.scene
    r = sc.render
    r.engine = "BLENDER_EEVEE"
    r.image_settings.file_format = "PNG"
    r.film_transparent = False
    sc.eevee.taa_render_samples = 16
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"

    cam = sc.camera
    created_cam = False
    if cam is None:
        cam_d = bpy.data.cameras.new("Walk_Cam")
        cam_d.lens = 55.0
        cam = bpy.data.objects.new("Walk_Cam", cam_d)
        sc.collection.objects.link(cam)
        sc.camera = cam
        created_cam = True

    saved_pos, saved_rot = cam.location.copy(), cam.rotation_euler.copy()
    saved_rx, saved_ry = r.resolution_x, r.resolution_y
    saved_act = arm_obj.animation_data.action if arm_obj.animation_data else None
    saved_frame = sc.frame_current

    if arm_obj.animation_data and action_name in bpy.data.actions:
        arm_obj.animation_data.action = bpy.data.actions[action_name]

    depsgraph = bpy.context.evaluated_depsgraph_get()
    foot_zs, sword_zs = [], []
    cell = 512
    r.resolution_x = cell
    r.resolution_y = cell
    r.resolution_percentage = 100

    dvec = Vector(cam_dvec).normalized()
    center = Vector((0.0, -0.04, center_z))
    cam.location = center + dvec * cam_dist
    cam.rotation_euler = (-dvec).to_track_quat("-Z", "Y").to_euler()

    strip_frames = [1, 7, 13, 19, 25, 31, 37, 43]
    tmp_dir = os.path.join(render_dir, "_tmp_walk")
    os.makedirs(tmp_dir, exist_ok=True)
    panel_imgs = []

    def _measure_mesh_min_z(ob: bpy.types.Object | None) -> float | None:
        if ob is None:
            return None
        md = ob.modifiers.get("NPR_Outline")
        was_vp = md.show_viewport if md is not None else False
        if md is not None and was_vp:
            md.show_viewport = False
        try:
            bpy.context.view_layer.update()
            ev = ob.evaluated_get(depsgraph)
            me_ev = ev.to_mesh()
            zv = [(ev.matrix_world @ v.co).z for v in me_ev.vertices]
            ev.to_mesh_clear()
            return min(zv) if zv else None
        finally:
            if md is not None and was_vp:
                md.show_viewport = True

    for idx, f in enumerate(strip_frames):
        sc.frame_set(f)
        bpy.context.view_layer.update()
        fz = _measure_mesh_min_z(body_ob)
        if fz is not None:
            foot_zs.append(fz)
        sz = _measure_mesh_min_z(weapon_ob)
        if sz is not None:
            sword_zs.append(sz)
        fp = os.path.join(tmp_dir, f"wk_{idx:02d}.png")
        r.filepath = fp
        bpy.ops.render.render(write_still=True)
        panel_imgs.append(_load_rgba_top_down(fp))
        try:
            os.remove(fp)
        except OSError:
            pass

    sheet = np.ones((cell * 2, cell * 4, 4), dtype=np.float32)
    for idx, img in enumerate(panel_imgs):
        rr, cc = idx // 4, idx % 4
        sheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = img
    strip_out = os.path.join(render_dir, "walk_strip.png")
    _save_top_down_png(sheet, strip_out)
    print(f"WALK_STRIP_SAVED path={strip_out}", flush=True)
    if foot_zs:
        print(f"WALK_FOOT_Z min={min(foot_zs):.4f} max={max(foot_zs):.4f}", flush=True)
    if sword_zs:
        print(f"WALK_SWORD_Z min={min(sword_zs):.4f}", flush=True)

    # 2x2 Key Angle Check (Contact f13 Front/Left-Side + Passing f19 Front/Back)
    key_panels = []
    for kf, dv in (
        (13, Vector((0.0, -1.0, 0.14))),
        (13, Vector((1.0, 0.0, 0.14))),
        (19, Vector((0.0, -1.0, 0.14))),
        (19, Vector((0.0, 1.0, 0.14))),
    ):
        sc.frame_set(kf)
        dv_n = dv.normalized()
        cam.location = center + dv_n * cam_dist
        cam.rotation_euler = (-dv_n).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        kp = os.path.join(tmp_dir, f"wkey_{kf}.png")
        r.filepath = kp
        bpy.ops.render.render(write_still=True)
        key_panels.append(_load_rgba_top_down(kp))
        try:
            os.remove(kp)
        except OSError:
            pass
    ksheet = np.ones((cell * 2, cell * 2, 4), dtype=np.float32)
    for idx, img in enumerate(key_panels):
        rr, cc = idx // 2, idx % 2
        ksheet[rr * cell:(rr + 1) * cell, cc * cell:(cc + 1) * cell, :] = img
    key_out = os.path.join(render_dir, "walk_key_angles.png")
    _save_top_down_png(ksheet, key_out)
    print(f"WALK_KEY_ANGLES_SAVED path={key_out}", flush=True)

    if gif_frames_dir is not None:
        os.makedirs(gif_frames_dir, exist_ok=True)
        cam.location = center + dvec * cam_dist
        cam.rotation_euler = (-dvec).to_track_quat("-Z", "Y").to_euler()
        r.resolution_x = 480
        r.resolution_y = 480
        for gi in range(gif_count):
            f = 1 + int(round(gi * float(cycle_frames) / float(gif_count)))
            sc.frame_set(f)
            bpy.context.view_layer.update()
            r.filepath = os.path.join(gif_frames_dir, f"gif_{gi:03d}.png")
            bpy.ops.render.render(write_still=True)
        print(f"WALK_GIF_FRAMES_SAVED dir={gif_frames_dir} count={gif_count}", flush=True)

    try:
        os.rmdir(tmp_dir)
    except OSError:
        pass

    sc.frame_set(saved_frame)
    if arm_obj.animation_data:
        arm_obj.animation_data.action = saved_act
    if created_cam:
        sc.camera = None
        bpy.data.objects.remove(cam, do_unlink=True)
    else:
        cam.location = saved_pos
        cam.rotation_euler = saved_rot
    r.resolution_x, r.resolution_y = saved_rx, saved_ry


def _export_clean_glb(arm_obj: bpy.types.Object, glb_path: str):
    """Strip reversible NPR toon/outline modifiers in-memory and export a clean PBR engine GLB."""
    npr_scripts = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")  # studio: vendored blender-skills (was ~/.agents/skills/...)
    if npr_scripts not in sys.path:
        sys.path.insert(0, npr_scripts)
    import toon_setup

    meshes = [
        o for o in bpy.data.objects
        if o.type == "MESH" and (
            o.parent == arm_obj or any(m.type == "ARMATURE" and m.object == arm_obj for m in o.modifiers)
        )
    ]
    mesh_names = [o.name for o in meshes]
    if mesh_names:
        toon_setup.run(objects=mesh_names, remove=True)
    for ob in meshes:
        for slot in ob.material_slots:
            mat = slot.material
            if mat and mat.use_nodes and mat.node_tree:
                bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is None or not bsdf.inputs["Base Color"].is_linked:
                    raise RuntimeError(f"Expected linked Principled BSDF Base Color on {ob.name}/{mat.name} after toon remove")

    os.makedirs(os.path.dirname(os.path.abspath(glb_path)), exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in [arm_obj, *meshes]:
        o.select_set(True)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.export_scene.gltf(
        filepath=glb_path,
        export_format="GLB",
        use_selection=True,
        export_apply=False,
        export_materials="EXPORT",
        export_skins=True,
        export_animations=True,
        export_nla_strips=True,
        export_yup=True,
    )
    print(f"ENGINE_GLB_EXPORTED path={glb_path} meshes={mesh_names}", flush=True)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--armature", default="ARM_Humanoid")
    p.add_argument("--weapon-side", default="L", choices=("L", "R"))
    p.add_argument("--weapon-style", default="staff", choices=("staff", "greatsword", "bow"))
    p.add_argument("--knight-cloth-rig", action="store_true", help="Add Cape_Upper/Mid/Lower & Tabard_Front bones + weights")
    p.add_argument("--archer-cloth-rig", action="store_true", help="Add elf-archer Cape_Upper/Mid/Lower & Tabard_Front bones + weights")
    p.add_argument("--render-walk", action="store_true", help="Render walk_strip.png and walk_key_angles.png")
    p.add_argument("--walk-gif-dir", default=None, help="Optional folder for 24-frame 3D walk GIF PNGs")
    p.add_argument("--render-attack", action="store_true", help="Render attack_strip.png and attack_key_angles.png")
    p.add_argument("--attack-gif-dir", default=None, help="Optional folder for 24-frame 3D attack GIF PNGs")
    p.add_argument("--render-dir", default=None)
    p.add_argument("--save", default=None)
    p.add_argument("--export-glb", default=None)
    args = p.parse_args(argv)

    arm_obj = bpy.data.objects[args.armature]
    body_ob = _find_body_mesh(arm_obj)
    if args.knight_cloth_rig and body_ob is not None:
        if SCRIPTS_DIR not in sys.path:
            sys.path.insert(0, SCRIPTS_DIR)
        import generic_humanoid_rig as generic_rig
        generic_rig.add_knight_cloth_rig(arm_obj, body_ob)
    elif args.archer_cloth_rig and body_ob is not None:
        if SCRIPTS_DIR not in sys.path:
            sys.path.insert(0, SCRIPTS_DIR)
        import generic_humanoid_rig as generic_rig
        generic_rig.add_archer_cloth_rig(arm_obj, body_ob)

    create_standard_animations(arm_obj, weapon_side=args.weapon_side, weapon_style=args.weapon_style)

    if args.render_dir:
        weapon_ob = next(
            (o for o in bpy.data.objects if o.type == "MESH" and o != body_ob and o.parent == arm_obj),
            None,
        )
        if args.render_walk:
            cam_dist = 4.25 if args.weapon_style == "greatsword" else 3.45
            render_walk_preview(
                arm_obj,
                body_ob,
                weapon_ob,
                args.render_dir,
                action_name="Walk_Ready",
                cycle_frames=48,
                cam_dist=cam_dist,
                gif_frames_dir=args.walk_gif_dir,
            )
        elif args.render_attack:
            atk_act = "Attack_Slash" if args.weapon_style == "greatsword" else ("Attack_Shot" if args.weapon_style == "bow" else "Cast_Spell")
            cam_dist = 4.60 if args.weapon_style == "greatsword" else 3.55
            center_y = -0.25 if args.weapon_style == "greatsword" else -0.05
            cam_dvec = (-0.72, -0.68, 0.16)
            render_attack_preview(
                arm_obj,
                body_ob,
                weapon_ob,
                args.render_dir,
                action_name=atk_act,
                cycle_frames=48,
                center_z=0.60,
                center_y=center_y,
                cam_dist=cam_dist,
                cam_dvec=cam_dvec,
                gif_frames_dir=args.attack_gif_dir,
                gif_count=24,
            )
        else:
            render_idle_preview(arm_obj, body_ob, args.render_dir)

    if args.save:
        os.makedirs(os.path.dirname(os.path.abspath(args.save)), exist_ok=True)
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=args.save)

    if args.export_glb:
        _export_clean_glb(arm_obj, args.export_glb)


if __name__ == "__main__":
    main()
