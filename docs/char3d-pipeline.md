# 3D character pipeline (char3d) — concept → 3D → sprite actions → pixel sprites

Status: **P1 implemented, offline-tested with test doubles** (fake Blender, stubbed Pixal3D call, mock ComfyUI for the
HTTP path). **Not yet run on a real Blender 5.3 / ComfyUI** — that is phase P6 on the production PC.

The owner's SOP (the source of every step and setting) is [`docs/char3d/CONCEPT_TO_3D_PIPELINE.md`](char3d/CONCEPT_TO_3D_PIPELINE.md);
pixel density notes: [`docs/char3d/PIXEL_DENSITY_GUIDE.md`](char3d/PIXEL_DENSITY_GUIDE.md).

## Flow and review gates

```
fourview (input: clean A-pose sheet Front/Left/Back/Right + standalone weapon image)
  → slice            prepare_multiview_inputs.py                     → G1 g1_fourview
  → model3d          ComfyUI Pixal3D body (4 views) + weapon (1 view), 1024 with 512 fallback, /free between
  → build            Blender stylize_npr_pipeline.py (assemble, 22-bone rig, actions, texture, engine GLB,
                     NPR .blend, renders) + qa_check (GLB) + rig_check (.blend)  → G2 g2_model
  → anim_walk        export_sprite_sequence.py + postprocess_pixel_seq.py (sets the shared framing)
  → anim_<action>    same with --framing-from walk                    → G3 g3_<action> (one gate per action)
  → sync             verify_idle_walk_sync.py (sprite_atlas_meta.json, transition checks) → G4 g4_sprites
  → library          pixel frames → animation assets (per action × direction) in the project
```

Only gates stop the pipeline. Approving a gate (with auto-continue on) queues a `char3d_run` job for the next
deterministic steps. Rerunning a node (or resubmitting the four-view) marks everything **downstream** `stale`; nodes that
are not downstream keep their state (redoing `anim_cast` leaves `g3_walk` approved).

Node statuses: `pending → running → done | failed`; gates `awaiting_review → approved | rejected`; plus `stale`.

### Rework reason codes

| Gate | Codes | Agent reruns |
|---|---|---|
| G1 | `missing_detail`, `outline_leak`, `wrong_order`, `other` | fourview (regenerate) / slice with `params.slot_order` |
| G2 | `geometry_collapse`, `texture_wrong`, `palette_off`, `weapon_grip`, `other` | fourview / build (profile `grade`, `rig`) / model3d |
| G3 | `clipping`, `foot_slide`, `silhouette[:<dir>]`, `timing`, `attack_style`, `other` | `anim_<action>` |
| G4 | `palette_shift[:<action>]`, `lost_detail[:<action>]`, `pop`, `other` | `anim_<action>` / `anim_idle` / sync |

A rework needs at least one reason code or one annotation (`{x, y, direction, frame, note}`); the review record
(`reviews.jsonl`) carries `suggested_rerun` so an agent knows what to redo.

**Approvals are human-only**: the studio UI (`POST /api/ops/char3d_review`) or the CLI with `--i-am-human`.

## Commands (same table drives CLI, HTTP `/api/ops`, and MCP — docs/mcp.md)

```bash
python -m artstudio char3d health                                   # Blender 5.3+, scipy, ComfyUI + 7 model files
python -m artstudio char3d create --project P --name "Purple Witch" --concept concept.png --weapon staff --attack-style quick_cast
python -m artstudio char3d submit --project P --character C --sheet turnaround_4view_clean.png --weapon staff_clean.png
python -m artstudio char3d run    --project P --character C [--wait]
python -m artstudio char3d queue  [--project P] [--status awaiting_review|rejected|all]
python -m artstudio char3d show   --project P --character C --gate g3_cast
python -m artstudio char3d review --project P --character C --gate g3_cast --decision rejected --reasons silhouette:left --note "..." --i-am-human
python -m artstudio char3d rerun  --project P --character C --node anim_cast --params '{"pixel_amp": 2.4}'
python -m artstudio char3d profile --project P --character C --patch '{"rig": {"grip_frac": 0.45}}'
```

## Setup on a user machine

- **Blender 5.3+** (required): `"blender_bin": "D:\\Blender 5.3\\blender.exe"` in `studio.config.json`, or `ARTSTUDIO_BLENDER`.
- **scipy** for the studio's Python: `pip install -e .[3d]` (or set `char3d.python_bin` to a Python that has it).
- **ComfyUI** with the Pixal3D models listed in `artstudio/char3d/comfy_prompts.py`; on a 6 GB card start it with
  `--lowvram`. The studio uploads/downloads through the API, so ComfyUI's install path is never used.
- `studio.config.json` → `"char3d"`: `min_blender`, `python_bin`, `comfy_vram_mode` (`free_after` | `keep`), `hd_size`
  (256), `pixel_canvas` (64), timeouts. GPU work (ComfyUI, Blender renders) is serialised by one lock.

## Data layout

```
<project>/characters/<cid>/char3d/
  pipeline.json   node states, params, outputs (paths relative to char3d/)
  profile.json    weapon, attack_style, grade, palette_profile, rig {body_h, weapon_h, grip_frac, head_lock}
  reviews.jsonl   append-only human decisions
  inputs/         concept + submitted four-view / weapon
  runs/<run_id>/  one folder per node run (logs, script outputs)
```

## Code

| Path | What |
|---|---|
| `artstudio/char3d/graph.py` | nodes, gates, reason codes, action table (SOP Step 5 frames / fps) |
| `artstudio/char3d/pipeline.py` | state machine + persistence |
| `artstudio/char3d/service.py` | `Char3DService` (create / submit / run / review / rerun / queue / health) |
| `artstudio/char3d/runners.py` | Blender, Python-tool and ComfyUI runners, GPU lock, health checks |
| `artstudio/char3d/comfy_prompts.py` | owner's Pixal3D API prompt builders (unchanged) |
| `artstudio/char3d/blender/` | owner's Blender scripts (only the blender-skills path changed) + `studio_qa.py` |
| `artstudio/char3d/blender/vendor/` | EL4CTEO/blender-skills @ ab601e2 (MIT): `_bpyx`, `bind_mesh`, `rig_check`, `toon_setup`, `qa_check` |
| `artstudio/char3d/tools/` | owner's Python tools (scipy); `prepare_multiview_inputs` no longer writes into `D:\ComfyUI\input` |
| `artstudio/ops.py` | declarative op table → CLI / HTTP (MCP in P3) |
| `tests/fake_blender.py`, `tests/test_char3d.py` | test double + tests |

## Known limits (next phases)

- Still character-specific from the owner's scripts: `texture_refine` purple-witch rules (`grade=witch`), body/staff
  object names `Mage_Body`/`Mage_Staff`, a weapon image is required → P5 (`profile.json` region rules).
- `staff_strike` attack and single-action keyframe regeneration (`generic_idle_anim --actions`) → P5. Today a G3 rework
  re-exports the action (pixel_amp / frames / palette); keyframe changes need a `build` rerun.
- Bone-overlay render pass for G3 → later in P1/P4 (needs real Blender to verify).
- UI review screens → P4 (data and HTTP ops are ready). MCP server → P3.
