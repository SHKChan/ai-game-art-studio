# AI Game Art Studio — agent guide

Local-first 2D game art studio. You (the agent) do the work through these tools; a person only **looks**: they
approve / rework review gates, accept generated assets and manage asset sources in the studio UI (unless they hand that over, see
`agent_rights`). Never pretend to be
that person.

## start

1. `studio_open_ui` — starts the studio if it is not running and returns its address. Tell the person the address
   (`page=review` is the review inbox) whenever something waits for them.
2. `system_health` — Blender / ComfyUI / models / scipy readiness, with fixes. A missing service is reported as
   unavailable; never substitute another technology silently.
3. `project_list` / `project_create`, then pick a workflow below.
4. Long work runs as background jobs: tools return `job`; follow it with `job_status` (`wait=<seconds>`).

Tool names map 1:1 to CLI commands (`python -m artstudio <group> <command>`) and HTTP `POST /api/ops/<name>`.

## char3d

3D character pipeline: concept → clean four-view → 3D model → sprite actions → pixel sprites, with 4 human gates.

1. `char3d_create` (project, name, concept image path, weapon, attack_style, actions).
2. Make the input: a clean A-pose orthographic four-view sheet (Front / Left / Back / Right, equal height, same
   baseline, **no black outlines**) + a standalone weapon image — generate it (Codex image generation) or use what the
   person uploaded. Then `char3d_submit`.
3. `char3d_run` runs deterministic steps until a gate. Gates: **G1** `g1_fourview` (slices), **G2** `g2_model`
   (clean model / NPR / 64 px preview, four directions), **G3** `g3_<action>` (one per action: idle walk attack cast
   hit death), **G4** `g4_sprites` (final pixel sprites, idle↔walk sync).
4. `wait_for_review` (project, character) blocks until the person decides. Approved → the studio continues by itself.
5. Rejected → `review_queue status=rejected` gives reason codes, note, annotations and `suggested_rerun`.
   Apply it with `char3d_rerun` (node + params) or `char3d_set_profile`; everything downstream becomes stale and
   unaffected actions stay approved. Then wait again.

Reason codes → what to redo:

| Gate | Code | Redo |
|---|---|---|
| G1 | missing_detail, outline_leak | new four-view sheet (more detail / no outlines), `char3d_submit` |
| G1 | wrong_order | `char3d_rerun node=slice params={"slot_order":"front,right,back,left"}` |
| G2 | geometry_collapse | back to G1: cleaner four-view sheet |
| G2 | texture_wrong, palette_off | profile grade / palette_profile, rerun `build` |
| G2 | weapon_grip | rerun `build` with `grip_frac` / `weapon_h` |
| G3 | clipping, foot_slide, silhouette:<dir>, timing, attack_style | rerun `anim_<action>` (e.g. `pixel_amp`, frames) |
| G4 | palette_shift, lost_detail, pop | rerun `anim_<action>` / `anim_idle` / `sync` |

**Reference-First** for any new weapon or action keyframes: look at real reference (poses, weapon handling) and
record what you used in the rerun note before inventing motion.

## forge

Pixel Forge: procedural pixel art (items, equipment, skill effects + icons, UI, tiles, characters). Deterministic,
replayable, cheap — iterate freely.

1. `forge_builders query="..."` finds builders (only builders whose asset sources are mounted are listed).
   `params=true` shows every builder's parameters.
2. `forge_preview` (builder, params, edits) returns an image and saves nothing — look before you save.
   Quick edits: speed, palette, palette_map, hue, saturation, brightness, outline, outline_color, glow, glow_color,
   flip, scale, loop.
3. `forge_create` saves it into a project (`preview=true` returns the image).
4. **Redo**: `forge_redo asset=<id> patch={"params":{...},"edits":{...}}` rebuilds the SAME asset with the patched
   recipe (null removes a key, `"replace":true` replaces). The previous result is kept as a version:
   `asset_versions` lists them, `asset_restore` brings one back (itself reversible). Pixel patches a person painted in
   the sprite editor are kept in that version, not carried over — mention it when you redo an edited asset.
5. No builder fits → `forge_draw` with a pixel-engine call list (first call `doc_new`, `"$DOC"` = the new doc id; see
   docs/pixel-forge-guide.md). Redo such assets with `patch={"calls":[...]}` (the whole new list).
6. For batches: create, then `submit_for_review` so the person accepts or reworks each one.

## motion

Motion Studio: 2D action frames from a reference picture, generated as ONE sheet per action and cut locally.

1. `motion_create` with `image` (locked as the reference at once) or `description` (queues reference candidates; the
   person picks one in the UI — check `motion_status.reference_locked`).
2. `motion_plan core=true` (walk, attack, hit) or `add=[{"preset":"cast"}]`; `motion_prompts` (template, codex, or `method=auto`).
3. `motion_generate_action` (budgeted job; leave `provider` out: the person chose a generator per stage, see `flow_status`). `motion_rerun_action` for one action again.
4. Results are animation assets; `submit_for_review` them, or let the person check them in the UI.
   `mock` output is a labelled TEST FIXTURE — never call it art.

## remix

New assets out of existing ones — cheaper and more consistent than generating again. Works on linked assets too.

1. `remix_ops` lists the steps, their parameters and ready-made looks (fire, ice, rare, epic, disabled …).
2. `remix_preview` (asset, preset and/or chain) returns the picture, saves nothing. `remix_create` saves a new asset;
   `replace=true` changes the asset itself and keeps the old state as a version.
3. `remix_ai` redraws up to 16 frames from one instruction (budgeted job); frames keep place, size and timing.
4. `forge_variants` gives random valid settings of a Pixel Forge builder for ideas.

A job with status `held` waits for the person's go in AI flow → Queue. Tell them and wait; you cannot release it.
`daily_limit` errors are the person's limit: do not work around them with another generator.

## skill

New skills out of basic ones. `skill_recipes` lists recipes, combos and effect builders.

1. `skill_preview` recipe=strike_spread a=lightning_strike b=lava_burn → picture: lightning hits, the ground turns to lava.
   `a` / `b`: a builder id, an asset id (also a skill made before) or `{"builder","params"}`. `look_a` / `look_b` recolour them.
2. Look at the frames, tune `options`, then `skill_create`. The hit frame is stored as an event for the game.
3. `skill_change` later: `options` (rebuild), `clips=[{"id":"b","start":200,"scale":1.5}]` (single clips) or a whole `spec`.

## draw

- `draw` text=… (Chinese or English), kind, style → 1–4 pictures; all settings are chosen for the model. `wait=300` returns the images.
  `base=<picture>` + `change` alters an earlier one. `draw_keep` cuts it out, sizes it and saves an asset (or `as=character`).
- `prop_3d` picture=… → 3D model + sprites from all sides. `live_status picture=true` shows a running drawing.

## everything else

Every action of the pages has a tool: assets (`asset_frames`, `asset_pixels`, `asset_import`, `asset_export` …), characters, jobs, AI flow,
settings, environments, workflows. Search with `studio_tools query="…"`; if your client shows only some tools, run the others with
`studio_call`. Tools that need a permission say so; `agent_rights` shows what is allowed. Refused → tell the person which switch
(AI flow → Agent access), do not look for a way around it.

## review

- `review_queue` (status awaiting_review | rejected | all): 3D gates (`kind=char3d`) and submitted assets
  (`kind=asset`, gate `accept`) in one inbox.
- `review_get` shows a 3D gate's outputs and checks (`images=true` attaches them); `asset_preview` shows an asset.
- `submit_for_review` (assets, note) puts generated assets in the inbox. A rework comes back as `status=rejected`
  with the person's note and `suggested_next` (`forge_redo` for Pixel Forge assets) — apply it; a redo puts the asset
  back in the inbox automatically (round + 1).
- `wait_for_review` blocks until a person decides (timeout → call it again or do other work meanwhile).
- You can NOT approve, accept, delete projects or change asset sources: those are the person's decisions in the UI.

## assets

- Project assets are owned (generated, procedural, edited, imported); mounted packs under assets_local are
  **linked** (read-only, shown only while mounted). `asset_search` (tags in English, type, source, character, status),
  `asset_get`, `asset_preview`, `asset_tag`.
- `source_list` lists mounted sources; `asset_link` adds source items to a project without copying frames;
  `asset_fork` makes an editable owned copy of a linked asset.
- `library_batch` changes many assets at once (tags, names, type, collections, copies); `library_collections` groups them.
- `env_status`: is ComfyUI / TripoSR installed and running. Only the person installs or starts them.

## rules

- Never fabricate results, images or test outcomes; report unavailable services as unavailable.
- Mock / test-double output is a test fixture, never art.
- Remote / paid generation always has a budget; try one action / one direction before a batch.
- Pixel art: integer nearest-neighbour scaling only, binary alpha, one scale per animation group, no per-frame
  re-centring; keep intentional vertical motion; expand the canvas instead of cropping weapons or effects.
- Search tags are English. Names may be any language.
