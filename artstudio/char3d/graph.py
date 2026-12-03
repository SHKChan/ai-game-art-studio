"""Character 3D pipeline graph: nodes, review gates and rework reason codes.

Flow (one per character; scripts = the owner's concept->3D->sprite pipeline, see docs/char3d/):

  fourview (input: sheet + weapon) -> slice (prepare_multiview_inputs) -> G1 g1_fourview
  -> model3d (ComfyUI Pixal3D body + weapon) -> build (Blender stylize_npr_pipeline: rig, actions,
     texture, engine GLB, NPR .blend, renders + qa_check / rig_check) -> G2 g2_model
  -> anim_walk (export_sprite_sequence + postprocess_pixel_seq; sets the shared framing)
  -> anim_<other> (same, --framing-from walk) -> G3 g3_<action>   (one gate per action)
  -> sync (verify_idle_walk_sync: atlas meta + transition checks) -> G4 g4_sprites -> library

Node kinds: ``input`` (an agent or the user supplies files), ``auto`` (the studio runs it), ``gate`` (a human
reviews it). Only gates stop the pipeline; ``input`` nodes wait for ``submit``.
"""
from __future__ import annotations

from ..util import StudioError

ACTIONS = ("idle", "walk", "attack", "cast", "hit", "death")
DIRECTIONS = ("down", "left", "right", "up")
# Studio-wide character directions (workspace.DIRECTION_SETS["four"]).
STUDIO_DIRECTION = {"down": "south", "left": "west", "right": "east", "up": "north"}
ATTACK_STYLES = ("staff_strike", "quick_cast", "none")
WEAPONS = ("staff", "bow", "greatsword")  # export_sprite_sequence --weapon-style; a weapon image is required
GRADES = ("chibi", "witch", "knight", "archer")       # ART3D_GRADE (albedo grading profile)
PALETTE_PROFILES = ("witch", "knight", "archer")      # postprocess_pixel_seq --palette-profile

# Per-action export/postprocess settings (SOP Step 5). attack depends on the weapon / attack_style.
ACTION_SPECS = {
    "walk": {"blender_action": "Walk_Ready", "cycle_frames": 48, "frames": 8, "fps": 10, "compare_frame": 2, "loop": True},
    "idle": {"blender_action": None, "frames": 8, "fps": 8, "compare_frame": 2, "loop": True, "pixel_amp": 2.8},
    "cast": {"blender_action": "Cast_Spell", "cycle_frames": 48, "frames": 12, "fps": 12, "compare_frame": 6, "loop": False},
    "hit": {"blender_action": "Hit_React", "cycle_frames": 24, "frames": 8, "fps": 14, "compare_frame": 3, "loop": False},
    "death": {"blender_action": "Death_Fall", "cycle_frames": 36, "frames": 8, "fps": 10, "compare_frame": 5, "loop": False},
    "attack": {"blender_action": None, "cycle_frames": 48, "frames": 12, "fps": 12, "compare_frame": 6, "loop": False},
}
ATTACK_ACTION = {"greatsword": "Attack_Slash", "bow": "Attack_Shot"}  # staff: see attack_style


def action_spec(action: str, weapon: str, attack_style: str) -> dict:
    spec = dict(ACTION_SPECS[action])
    if action == "attack":
        if weapon in ATTACK_ACTION:
            spec["blender_action"] = ATTACK_ACTION[weapon]
        elif attack_style == "quick_cast":
            spec["blender_action"] = "Cast_Spell"
        elif attack_style == "staff_strike":
            raise StudioError("attack_style staff_strike (new staff strike animation) is not implemented yet (plan P5); "
                              "use quick_cast or none", code="not_implemented")
        else:
            raise StudioError("attack_style none: this character has no attack action", code="bad_request")
    return spec

REASONS = {
    "g1": ("missing_detail", "outline_leak", "wrong_order", "other"),
    "g2": ("geometry_collapse", "texture_wrong", "palette_off", "weapon_grip", "other"),
    "g3": ("clipping", "foot_slide", "silhouette", "timing", "attack_style", "other"),
    "g4": ("palette_shift", "lost_detail", "pop", "other"),
}
# Reason code -> the node an agent should rerun (``{action}`` is filled for G3).
REWORK = {
    "g1": {"missing_detail": "fourview", "outline_leak": "fourview", "wrong_order": "slice", "other": "fourview"},
    "g2": {"geometry_collapse": "fourview", "texture_wrong": "build", "palette_off": "build",
           "weapon_grip": "build", "other": "model3d"},
    "g3": {k: "anim_{action}" for k in REASONS["g3"]},
    "g4": {"palette_shift": "anim_{action}", "lost_detail": "anim_{action}", "pop": "anim_idle", "other": "sync"},
}
REWORK_HINT = {
    "missing_detail": "regenerate the four-view sheet (more detail, same design)",
    "outline_leak": "regenerate the four-view sheet without black outlines",
    "wrong_order": "rerun slice with params.slot_order",
    "geometry_collapse": "back to G1: regenerate a cleaner four-view sheet",
    "texture_wrong": "fix the character profile (grade / region rules), rerun build",
    "palette_off": "fix the profile grade / palette_profile, rerun build",
    "weapon_grip": "rerun build with params.grip_frac / weapon_h",
    "clipping": "rerun this action (params.pixel_amp / frames); keyframe fixes need generic_idle_anim (P5)",
    "foot_slide": "rerun this action (foot lock / timing)",
    "silhouette": "rerun this action; the reason names the direction (silhouette:<dir>)",
    "timing": "rerun this action with other frame count / timing",
    "attack_style": "set profile attack_style and rerun the attack action",
    "palette_shift": "rerun the named action with another params.palette_profile",
    "lost_detail": "rerun the named action with a higher params.pixel_amp",
    "pop": "idle<->walk transition: rerun anim_idle",
    "other": "read the note and annotations",
}

STATUSES = ("pending", "running", "done", "failed", "awaiting_review", "approved", "rejected", "stale")
DONE = ("done", "approved")


def build_graph(actions: list[str] | tuple[str, ...] = ACTIONS) -> list[dict]:
    acts = check_actions(actions)
    nodes = [
        {"id": "fourview", "kind": "input", "stage": "g1", "deps": []},
        {"id": "slice", "kind": "auto", "stage": "g1", "runtime": "python", "deps": ["fourview"]},
        {"id": "g1_fourview", "kind": "gate", "stage": "g1", "deps": ["slice"]},
        {"id": "model3d", "kind": "auto", "stage": "g2", "runtime": "comfy", "gpu": True, "deps": ["g1_fourview"]},
        {"id": "build", "kind": "auto", "stage": "g2", "runtime": "blender", "gpu": True, "deps": ["model3d"]},
        {"id": "g2_model", "kind": "gate", "stage": "g2", "deps": ["build"]},
    ]
    # walk is rendered first: its sprite_meta.json locks the shared ortho scale / pivot for every action.
    for a in ["walk"] + [x for x in acts if x != "walk"]:
        deps = ["g2_model"] if a == "walk" else ["g2_model", "anim_walk"]
        nodes.append({"id": f"anim_{a}", "kind": "auto", "stage": "g3", "runtime": "blender", "gpu": True,
                      "action": a, "deps": deps})
        nodes.append({"id": f"g3_{a}", "kind": "gate", "stage": "g3", "action": a, "deps": [f"anim_{a}"]})
    nodes += [
        {"id": "sync", "kind": "auto", "stage": "g4", "runtime": "python", "deps": [f"g3_{a}" for a in acts]},
        {"id": "g4_sprites", "kind": "gate", "stage": "g4", "deps": ["sync"]},
        {"id": "library", "kind": "auto", "stage": "done", "runtime": "python", "deps": ["g4_sprites"]},
    ]
    return nodes


def check_actions(actions) -> list[str]:
    acts = list(dict.fromkeys(actions or ACTIONS))
    for must in ("idle", "walk"):  # walk sets the shared framing; idle<->walk is the sync check
        if must not in acts:
            acts.insert(0, must)
    bad = [a for a in acts if a not in ACTIONS]
    if bad:
        raise StudioError(f"Unknown 3D actions: {bad}; use {list(ACTIONS)}", code="bad_request")
    return acts


def descendants(nodes: list[dict], nid: str) -> list[str]:
    """All nodes downstream of nid (graph order)."""
    out: set[str] = set()
    frontier = {nid}
    while frontier:
        nxt = {n["id"] for n in nodes if set(n["deps"]) & frontier} - out
        out |= nxt
        frontier = nxt
    return [n["id"] for n in nodes if n["id"] in out]


def gate_preview_node(nodes: list[dict], gate: str) -> str:
    """The auto node whose outputs a gate shows (its single dependency)."""
    g = next((n for n in nodes if n["id"] == gate), None)
    if not g or g["kind"] != "gate":
        raise StudioError(f"Unknown gate {gate}", code="bad_request")
    return g["deps"][0]


def check_reasons(gate_stage: str, reasons: list[str]) -> list[str]:
    allowed = REASONS[gate_stage]
    out = []
    for r in reasons or []:
        base, _, arg = str(r).partition(":")
        if base not in allowed:
            raise StudioError(f"Unknown reason code {r!r} for {gate_stage}; use {list(allowed)}", code="bad_request")
        if gate_stage == "g4" and arg and arg not in ACTIONS:
            raise StudioError(f"G4 reason argument must be an action: {list(ACTIONS)}", code="bad_request")
        if base == "silhouette" and arg and arg not in DIRECTIONS:
            raise StudioError(f"silhouette direction must be one of {list(DIRECTIONS)}", code="bad_request")
        out.append(r)
    return out


def suggested_rerun(gate: dict, reasons: list[str]) -> list[dict]:
    """Map reason codes to {node, reason, hint} so an agent knows what to redo."""
    seen, out = set(), []
    for r in reasons:
        base, _, arg = r.partition(":")
        action = gate.get("action") or (arg if arg in ACTIONS else "")
        node = REWORK[gate["stage"]][base].format(action=action or "walk")
        key = (node, base)
        if key not in seen:
            seen.add(key)
            out.append({"node": node, "reason": r, "hint": REWORK_HINT.get(base, "")})
    return out


def preview_files(stage: str, outputs: dict) -> list[str]:
    """Up to four output images (paths relative to the char3d root) that stand for a gate in lists."""
    o = outputs or {}
    if stage == "g1":
        return [o["views"][v] for v in ("front", "left", "back", "right") if v in (o.get("views") or {})]
    if stage == "g2":
        return [x for x in o.get("renders", []) if str(x).endswith(".png")][:4]
    if stage == "g3":
        return [o["pixel"][d][0] for d in DIRECTIONS if (o.get("pixel") or {}).get(d)]
    return [v for k, v in o.items() if isinstance(v, str) and v.endswith(".png")][:1]
