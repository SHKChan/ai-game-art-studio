# Changelog

All notable changes to this project. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/). The current version is in [VERSION](VERSION).

## [Unreleased]

## [0.11.0] — 2026-12-27

### Added
- **AI easel** (docs/easy.md): ComfyUI and TripoSR without nodes or settings. One job installs the program, starts it and downloads
  a model that fits the graphics card; then: what, which look, one sentence (Chinese or English), draw. Built-in Chinese → English
  word list, automatic settings per model, "change it", cut-out on uneven backgrounds, real pixels, straight to Motion Studio or 3D.
- **Picture to 3D**: checks the picture first, 3D view in the page (WebGL2, no library), `.glb` download.
- **Errors in plain words** with buttons that fix them (draw smaller, memory-saving mode, start, mirror, repair).
- **Live dashboard** and progress pill: picture while it is drawn, step, speed, time left, graphics card, ComfyUI queue, log.
- **Skill composer** (docs/skills.md): two basic skills + how they meet = a new one ("lightning strikes, the ground turns to lava").
  6 recipes, 8 ready-made combinations, timeline, stays editable, own skills can be combined again.
- **Agents can do everything the pages can** (`artstudio/ops_studio.py`, 70+ new operations, docs/mcp.md), with six permissions the
  person switches on *Agent access*. `--tools core` + `studio_tools` / `studio_call` for clients with a small tool limit. A test
  fails when a new changing UI route has no operation.
- Tests: `tests/test_easy.py`, `tests/ui_easy_playwright.py`; the mock ComfyUI sends preview pictures.

### Changed
- Approvals, installs, settings and deleting for good were impossible for agents; now they are off by default and can be allowed.
  A decision taken by an agent is recorded as the agent's.
- The studio starts ComfyUI with `--preview-method auto`.

### Fixed
- The Hugging Face token was sent to a mirror when one was set; it now goes to huggingface.co only.
- Prop 3D: pictures with an uneven background were refused as "not a solid colour".

## [0.10.0] — 2026-12-27

### Added
- **Environments** (`artstudio/envs/`, docs/workbench.md): one-click install, start / stop, log and adoption of ComfyUI; one-click
  TripoSR without build tools; resumable model downloads; GPU and disk report. Installs run in their own job lane.
- **Connections**: OpenAI-compatible, Gemini, Stable Diffusion WebUI, extra ComfyUI servers and free-form HTTP endpoints as
  generators; OpenAI-compatible chat servers (Ollama, LM Studio …) as prompt writers. Keys are kept outside config and workspace.
- **Settings page** for `studio.config.json` with validation; changes apply without a restart where possible.
- **AI flow**: generator per stage, profiles, prompt rules, "wait for my go", daily limits, usage, pausable queue, edit before
  start, run again with changes, and a record of the prompt, parameters and raw picture of every call.
- **Remix**: 29 steps (colour, shape, motion, combining), 20 ready-made looks, own looks, batches, AI redraw, 3D turnaround of
  props; Pixel Forge "Ideas".
- **Library**: collections, favourites, saved searches, details with origin, multi-select actions, keyboard, trash with undo,
  duplicates, disk use, copy / move between projects, drop files anywhere to import.
- Ops / MCP tools: `remix_ops`, `remix_preview`, `remix_create`, `remix_ai`, `forge_variants`, `library_batch`,
  `library_collections`, `trash_restore`, `flow_status`, `env_status`. Workflows `sd-text-to-image-lora`, `sd-image-to-image-lora`.
- Tests: `tests/test_workbench.py` (40), `tests/ui_workbench_playwright.py`, doubles `fake_ai_server.py`, `fake_triposr.py`.

### Changed
- Motion Studio, the animation editor and manual generation offer every generator and profile, with model lists read from the
  ComfyUI server instead of typed file names and raw JSON. "Generation & workflows" moved to AI flow.
- Library: a click selects and shows details, a double click opens the editor.
- `provider` of the motion ops defaults to `auto` (route of the stage, else codex).
- Job files are cached for listings; job lists carry `calls` instead of the full trace.

### Fixed
- **ComfyUI img2img never started on a real server**: uploads go to a subfolder that `/object_info` does not list, so the check
  before the run rejected them as invalid. Found with ComfyUI 0.50.
- ComfyUI's plain routes are deprecated; `/api/…` is used when the server has it.
- A page opened twice in quick succession (reload + click, double click in the menu) showed its content twice.
- Animation editor wider than the window; "null" shown for frames without generation data; stale asset count in the project menu;
  text typed into Motion Studio could be lost when the page refreshed itself.

### Added (earlier phases P1–P4)
- **New UI shell, phase P4** (`artstudio/web/`): left navigation (Review · Characters · Pixel Forge · Asset manager ·
  Export; Agent activity · System & settings) with a sub-menu per section instead of 10 top tabs and "More tools";
  top bar with project, Ctrl+K command palette and three health dots (ComfyUI / Blender / Codex) that explain why and
  how to fix. Darker neutral look (grey canvas without colour cast, one accent for "needs you").
  - **Review inbox** as the start page (`review.js`): 3D gates and agent-submitted assets (grouped into batches),
    sent-back items, running jobs, recent assets, the sentence to give an agent and MCP registration state.
  - **Review view**: G3 four directions on one clock, integer zoom, pixel / HD frames, backgrounds, foot line, pixel
    grid, onion skin, keyframe strip, click-to-pin annotations (direction + frame), reason codes with direction /
    action arguments, preview of what the agent will rerun, review history; G1 / G2 / G4 as an image gallery with
    zoom; batch accept view with per-asset accept / rework note. Keys A / R / J / K / space / ←→ / 1–4.
  - **Characters board** (`board.js`), **Agent activity** (`activity.js`, replaces the jobs dock; shows who ran each
    job), **System & settings** (`system.js`: services with reasons and fixes, MCP registration, project settings,
    danger zone moved here).
  - Pixel Forge: sticky save bar at the top, "↻ Redo this asset" + versions for saved assets; "↻ Redo in Pixel Forge"
    in the Library and the animation editor.
- Ops `char3d_list` (board data) and `mcp_status` (UI only); `review_queue` items carry previews / names / thumbs and
  `review_get` the rework map (reason → node + hint); jobs record `by` (human / agent / studio).
- `tests/seed_review_demo.py` (fixture workspace for UI work), `tests/ui_review_playwright.py` (review flow, dark/light ×
  en/zh screenshots); `tests/ui_playwright.py` updated for the new navigation.
- **MCP server, phase P3** (`artstudio/mcp/`, docs/mcp.md): stdlib JSON-RPC over stdio (`python -m artstudio.mcp`),
  tools generated from the op table (39 tools; human-only ops / params hidden and refused), images returned as MCP image
  content, `studio_guide` (`artstudio/agent_guide.md`) and three prompts (`new_character_3d`, `forge_batch`,
  `rework_from_review`). Calls are proxied to the running web studio over a token-protected agent channel
  (`/api/agent/ops/<name>`, token in `<workspace>/run/studio.json`); the studio is started in the background when
  needed (`serve --auto-port`, `.env` applied) and keeps running. `.mcp.json` for Claude Code in this repo;
  `python -m artstudio mcp install|uninstall|status|tools --client claude|codex|all` for user-level registration.
- New ops (CLI + HTTP + MCP): `studio guide|url|projects|new-project|job|cancel-job`, `forge builders|preview|create|redo|draw`,
  `motion create|status|plan|prompts|generate|rerun` (+ human-only `pick`), `review submit|wait` (+ human-only `decide`),
  `assets tag|preview|versions|restore`; `review_queue` now lists submitted assets next to the 3D gates;
  `review_get images=true`.
- **Pixel Forge redo + versions**: `forge_redo` rebuilds a procedural asset in place from its patched recipe; the old
  result is kept as a full version (frames, source / base frames, patches, recipe). Review inbox ("accept" gate) for
  generated assets: `submit_for_review` → person accepts / reworks → `forge_redo` → back in the inbox (round + 1).

- **Asset manager, phase P2** (`artstudio/assets/`, docs/asset-sources.md): mounted **sources** (folder + descriptor:
  id, title, licence, redistributable, adapter, config) replace the hard-coded pack modules; generic adapters
  `image_folder`, `character_strips`, `tiled_tmx`, `effect_frames`, `layered_character` hold no pack names or tags
  (moved to `artstudio/assets/descriptors/*.json`); user `source.json` folders under `assets_local/sources/` or
  `assets_local/packs/` are picked up without code changes.
  - **Linked assets**: adding pack items to a project now stores a link (`projects/<pid>/links/<aid>.json`); frames are a
    cache under `<workspace>/cache/linked/`, deleted and hidden (assets, characters, search, UI, agents) while the
    source is unplugged, restored when it is back. Linked assets are read-only; `assets fork` makes an owned copy with
    `derived_from`. Owned copies (`--copy`) only for redistributable sources. Backups skip `cache/`.
  - `AssetIndex` (`artstudio/assets/index.py`): one search over owned + linked (+ not-yet-added source items).
  - Pixel Forge builders declare `REQUIRES_SOURCES` (source ids or `provides` capabilities); Character Kit is hidden
    until a source provides `craftpix-4dir-base`.
  - **Descriptors live in the pack folder** (`source.json`); the repo only ships templates
    (`artstudio/assets/templates/`, incl. `craftpix-base` and `character-pack`). A folder without one is listed as
    *unrecognised* and the user chooses: use the matching template, fill it in by hand (checked against the folder),
    or ignore it (`.artstudio-ignore`) — UI cards in Asset Import → Asset packs, CLI `assets use-template|describe|ignore`
    (human-only). Installers write the template themselves. `craftpix-base` is a normal mounted source: the Character
    Kit finds it by capability, not by folder name.
  - Linked-asset caches are rebuilt by a background job (`materialize_links`); listings never block on it. Mount
    checks are cached for 2 s per listing.
  - Ops → CLI `artstudio assets sources|search|show|link|fork|migrate` and HTTP `/api/ops/*`; `migrate --confirm` is
    human-only. Manifest fields `ownership`, `link`, `derived_from` (asset schema, additive).
- **3D character pipeline, phase P1** (`artstudio/char3d/`, docs/char3d-pipeline.md): the owner's concept → four-view →
  ComfyUI Pixal3D → Blender rig/NPR → sprite actions → 64 px pixel sprites pipeline, driven by a gated state machine
  (G1 four-view, G2 model, G3 one gate per action, G4 sprites; `pipeline.json` + append-only `reviews.jsonl`;
  reruns mark only downstream nodes stale). Human-only approvals; reworks need reason codes / annotations and carry a
  suggested rerun for the agent. Runners for Blender (fixed argv, timeout, cancel, log), the studio's Python (scipy
  tools) and ComfyUI (upload / `/view` download, 1024→512 fallback, `/free`), one GPU lock.
  - Owner scripts integrated with path changes only: `artstudio/char3d/blender/` (stylize_npr_pipeline,
    assemble_and_rig, generic_humanoid_rig, generic_idle_anim, texture_refine, export_sprite_sequence) and
    `artstudio/char3d/tools/` (prepare_multiview_inputs, postprocess_pixel_seq, verify_idle_walk_sync); Pixal3D prompts
    in `comfy_prompts.py`; SOP copied to `docs/char3d/`; UI workflow to `workflows/comfyui/char3d/`.
  - Vendored EL4CTEO/blender-skills @ ab601e2 (MIT): `_bpyx`, `bind_mesh`, `rig_check`, `toon_setup`, `qa_check`
    (`artstudio/char3d/blender/vendor/`) — no more `~/.agents/skills` dependency.
  - Declarative op table `artstudio/ops.py` → CLI `artstudio char3d create|submit|run|rerun|profile|queue|show|review|health`
    and HTTP `GET /api/ops`, `POST /api/ops/<name>` (MCP next).
  - Config: `blender_bin` / `ARTSTUDIO_BLENDER`, `char3d` block; optional extra `pip install -e .[3d]` (scipy).
  - Tests: `tests/test_char3d.py` with the `tests/fake_blender.py` test double (fixtures only, never art).
- **Dark-fantasy UI themes** (`artstudio/procedural/_ui.py`, `artstudio/web/i18n.js`): added `dark_gold` and
  `dark_ember` themes (deep slate-purple / ember-crimson fills with bronze-gold bevelled frames and L-corner brackets)
  across `ui_panel`, `ui_button`, `ui_bar`, and `ui_frame`.
- **Character kit & JRPG skill/status icon additions** (`artstudio/charkit/`, `artstudio/procedural/`):
  - `charkit/equip.py`, `charkit/skeleton.py`, `charkit/presets.py`: added `plume` helmet crest for `knight`, optional
    metallic rim/emblem support on `shield()` (`("steel", "crimson", "gold")`), and grey robe colourway for
    `necromancer`; updated `tests/test_character_kit.py`.
  - `procedural/skill_icon.py`, `procedural/status_icon.py`: added `framed` toggle and 14 RPG class skill badges
    (`whirlwind`, `rend`, `shield_stance`, `war_cry`, `quick_shot`, `arrow_volley`, `piercing_arrow`, `arcane_bolt`,
    `fireball`, `detonate`, `soul_bolt`, `corpse_blast`, `skeleton_summon`, `bone_shield`), plus `bleed` status badge.
- **Customizable `assets_local` directory** (`artstudio/config.py`, `Studio`, CLI, Web UI): configure a custom folder
  for `packs/`, `craftpix-base/`, and `character_pack/` (including cloud-synced offline-access folders such as Google
  Drive for Desktop) via `studio.config.json` (`"assets_local"`), `ARTSTUDIO_ASSETS_LOCAL`, `--assets-local`,
  `start.ps1 -AssetsLocal`, `start.sh --assets-local`, or **Asset Import → Asset packs → Local assets folder**
  (`GET/POST /api/config/assets-local`). Setup/export scripts respect the configured location by default.

### Changed
- Version snapshots can be full; `restore_version` restores source / base frames too and refuses versions whose frames
  are gone (the empty "created" entry, versions from before a redo). `/health` reports the server pid; `make_server`
  publishes the real port when given 0 / `auto_port`.
- `artstudio/packs/` is now a compatibility layer over the source registry (tiny_rpg / dungeon / pvfx modules removed);
  `GET /api/packs` lists mounted packs only (+ `unmounted` install hints).

### Fixed
- **Windows atomic JSON writes** (`artstudio/util.py`): `write_json` now retries `os.replace` briefly on transient
  `PermissionError` (`WinError 5`) from antivirus/indexer locks.

## [0.9.0] — 2026-11-27

Asset packs and search tags: import the Tiny RPG characters, the Craftpix pixel dungeon and the PVFX Foundry spells,
then find anything by English tags.

### Added
- **Asset packs** (`artstudio/packs/`, `scripts/setup_asset_packs.py`). Downloaded pack ZIPs install into the
  git-ignored `assets_local/packs/`; the setup script recognises each pack from its contents. Each pack item becomes
  a normal asset with the pack's own cells, pivot, timing, loop/hold, soft alpha and blank frames.
  - `tiny-rpg`: Soldier, Orc, Demon A, Blood Monster A. 26 action animations plus the arrow. Each character gets a
    side-view character record.
  - `craftpix-dungeon`: 8 tilesets (tile grid stored as `asset.tileset`) and 15 animated props (torches, braziers,
    candles, gates/doors, chests, lever, spike trap). The `Dungeon1.tmx` sample map is rendered with its animated tiles
    by a small Tiled renderer.
  - `pvfx-foundry` (CC0): 253 effects read from the grid manifests. Options: `lit`/`strict` tier and colour variants.
  - UI: **Asset Import → Asset packs** browser with thumbnails, tag chips and select/import buttons; it runs as an
    `import_pack` job.
  - CLI: `artstudio packs list | items | import`; `artstudio retag --project P` adds the new tags to assets saved
    before 0.9.
  - API: `GET /api/packs`, `GET /api/packs/<pack>/items`, `GET /api/packs/<pack>/thumb`,
    `POST /api/projects/<pid>/packs/import`.
- **Search tags** (`artstudio/tagging.py`). Tags are English only: they are normalised on every save, and tags with
  other characters are dropped. Every Pixel Forge builder has tags for scene, monster, and skill element/role; they
  are copied onto the assets it makes. Character-kit presets are tagged `hero`, or `monster`/`enemy`/`undead` for the
  necromancer and the skeleton. Tags show in `/api/forge/builders`.
- **Tag search in the UI**: Library tag chips (all selected tags must match; search words match name, id and tags),
  Pixel Forge gallery search by tag, and tags in tooltips.
- Docs: [docs/asset-packs.md](docs/asset-packs.md) (packs, tag vocabulary, adding a pack). 15 new tests run on
  synthetic fixture packs; one more runs against the real packs when they are installed.

- **Delete project**: Library → *Danger zone* → *Delete project…*. You type the project name to confirm. The project
  folder moves to `<workspace>/_trash/`, so you can restore it by moving it back into `projects/`. Projects with
  queued or running jobs can't be deleted. Also available as `DELETE /api/projects/<pid>` (`{"confirm": name}`) and
  `artstudio project delete <id>`.

### Changed
- Characters that came with their animations (pack imports) now show their idle frame and an "N animations imported"
  count on Home and in the Library. Clicking one opens the Library filtered to that character, not Motion Studio's
  reference step.
- `normalize_group` accepts blank frames when at least one frame has content (pauses inside effects).
- QA: assets that keep the source cells (`animation.source_cells`), soft alpha (`animation.soft_alpha`) or blank frames
  (`animation.blank_frames_ok`) report these as information instead of clipping, partial-alpha or empty-frame problems.

## [0.8.1] — 2026-11-27

### Fixed
- **Pixel Forge layout**: option chips no longer run past the panel edge — a parameter with many options (character
  kit actions, presets) puts its label above a full-width, wrapping chip row.
- **Colour scheme vs. palette swatches**: the builder parameter `color` is now labelled *Colour scheme* (配色方案) and the
  swatch section *Palette tweaks* (调色板微调) with a one-line explanation. Swatch edits are stored by colour
  (`edits.palette_map`, base colour → replacement) instead of a full palette by index, so switching the colour scheme
  after editing a swatch now changes the picture (before, the old palette silently overrode the new scheme). The
  swatches rebuild when the scheme changes. `edits.palette` (by index) still works for saved recipes.
- **Treasure chest looked cut off at the back right**: the oblique depth offset was so small that the right side face
  was a sliver with a steep notch at the bottom; the side is now a readable face (`chest`, `chest_open`).

## [0.8.0] — 2026-11-27

Casters cast, archers draw with their hand, and the undead arrive: necromancer and a see-through skeleton soldier.

### Added
- **Character kit: `Cast_Spell`** — synthesised spell cast (rune circle under the feet, motes gathering at the staff
  head, staff raised with a glowing head, burst + bolt flying forward, recover) for all four facings. **Mage, priest and
  necromancer now cast for `Sword_Attack`** instead of swinging the staff like a sword (`presets.ATTACK`).
- **`necromancer` preset**: black hood, glowing green eyes, dark robe, black cape, skull staff, green magic.
- **`skeleton` preset** built on the base body: skin re-materialled as bone (pack shading kept), ribs / spine / pelvis,
  skull head with dark sockets, glowing pupils, nasal hole and teeth; old iron sword. Plays every base action.
- **`Summon_Rise`**: the character climbs out of the ground inside a necromantic circle (crack, dirt, wisps) — the
  skeleton's entrance when a necromancer summons it.
- Outfit keys `magic`, `eyes`, `skeleton`, `hair: None`, and costume pieces that set the three casters apart:
  `pattern: stars`, `sash`, `robe_trim`, `stole`, `mantle`, `emblem`, `hem: tattered` (robe + cape), `collar: spikes`,
  `pauldrons: skull`, `face_shadow`, `buckle`; headgear `mitre`.

### Changed
- **Casters look distinct**: mage = wizard hat, star-patterned blue robe, red sash; priest = hood + mitre, gold stole,
  shoulder mantle (no belt); necromancer = shadowed face with glowing eyes, bone-spike collar, skull pauldrons, tattered
  dark robe and black cape.
- **Skeleton reads as a skeleton**: skull with big dark sockets, teeth, jaw hinge, cracked cranium, pinched temples and
  a narrow jaw; see-through body — the torso is a single spine pole (collarbone and pelvis bars to hang the limbs on,
  placed from the chin so they follow the pose) and every limb is thinned to one outlined bone; a small wooden round
  shield with a metal band on the off hand (outfit `shield`); stiff, jerky, slower movement (outfit `stiff`: every other
  in-between frame dropped, the action played 1.35× slower). Its sword attack is a short telegraphed chop (rest → small
  raise, held → quick strike → stuck → slow recover, `charkit.STIFF_POSES`) with no swing trail.
- **Faster Pixel Forge**: `Engine.run` / `replay` batch their writes — each document and its recipe are saved once at
  the end instead of after every call (a builder sends 10–100 calls and every save rewrote all cels). Builder call
  lists are cached per (builder, params), so editor tweaks (speed, colours, outline …) skip the build; the preview no
  longer builds twice. Character kit preview 0.7 s → 0.1 s in the cloud test box, test suite 108 s → 72 s.

### Fixed
- **Bow attack: the string now follows the draw hand.** In the side views the pose's own arms are replaced by drawn
  arms — bow arm to the grip, draw arm shoulder → elbow → hand — and the string is pulled exactly where the hand is
  (nock → draw → anchor under the chin → release, hand flies back). Before, the string went to a fixed point at the
  face while the pose's hand stayed far behind.
- **Windows: Pixel Forge preview / thumbnails crashed with `PermissionError: [WinError 5] Access is denied`** when the
  engine renamed a just-written cels folder or `doc.json` (antivirus / indexer briefly lock new files). Renames now
  retry with a short back-off.

## [0.7.0] — 2026-11-27

Pixel Forge gets a character kit: a 4-direction base character with five fantasy class costumes and a bow attack.

### Added
- **Character kit** (`artstudio/charkit/`, Pixel Forge builder `character_kit`, gallery group *Characters*): the Craftpix
  4-direction base character (male / female, 64×64, 13 actions with per-frame durations read from the .aseprite files)
  plus five class presets drawn on every frame — `knight`, `mage`, `ranger`, `priest`, `berserker` (helmets / hats /
  hoods / circlet, plate / leather / fur armour, robes with trim, tabard, belts, capes; sword recolour, axe, orb and
  cross staffs).
- **`Bow_Attack`**: synthesised bow shot on the sword-attack body poses (ready → nock → draw → full draw → release →
  follow-through → recover) for all four facings; right-handed archer (bow in the left hand), bow faces the viewer in
  the front view, no arms visible from the back.
- `scripts/setup_character_base.py` (unzip the packs into git-ignored `assets_local/craftpix-base/`, or set
  `ARTSTUDIO_CHARKIT_DIR`) and `scripts/make_character_pack.py` (sprite sheets, GIF previews, `meta.json`).
- Builder `LOOP` may be a function of the params (character idle / walk / run loop, attacks don't); the Forge loop
  checkbox follows the variant.
- `tests/test_character_kit.py` (7 tests; the 5 render tests skip without the local pack).

### Fixed
- Near-side weapon layering: facing right, a right-handed character's sword is drawn over the face and headgear;
  facing left it stays behind the body.
- Death frames: no cape or long hair on the lying body; a staff falls flat instead of standing upright.

### Notes
- The Craftpix art is **not** committed (`assets_local/` is git-ignored): its free licence forbids redistribution.
  Exports made from it are for use in your own games only.

## [0.6.0] — 2026-11-27

Pixel Forge gets a JRPG kit for tactics / idle-dungeon games: top-down grid skills, item / skill / status icons and a
themed UI kit.

### Added
- **Top-down grid skills** (`procedural/_ground.py` convention: width `tiles*32`, the bottom square is the ground cells,
  headroom above; pivot = cell centre): `lava_burn` (熔岩灼地 — cracks glow, magma floods the cells, burning loop, cools;
  tags cast/burn/fade, `phase` param), `meteor`, `fire_pillar`, `earth_spike`, `whirlpool`, `gale`, `ice_field`,
  `holy_judgment`, `dark_vortex`, `life_drain`. Each has colour variants and a `tiles` size.
- **Icon renderer** (`procedural/_icon.py`): icons are designed on a 32-unit grid and drawn at **32 / 48 / 64 px**
  (`size`, default 48); every part is lit per pixel like the original potion builder — height field from the distance to
  the part edge → normal → top-left light → 5-tone hue-shifted ramp with ordered dithering, plus styles (metal, blade,
  gem with internal glow, glass, wood grain, soft cloth) and specular highlights; selective outline; rarity slot.
- **Icon kits** built on it: `weapon_icon` (8 kinds × 5 tiers), `armor_icon` (8 × 5) — each tier (bronze → iron →
  mithril → gold → dark) changes the **design** (fullers, guards, wings, horns, serration, trident, kite shield, crowned
  helm …), not just the colour; `consumable_icon` (8 kinds × 3 grades: different bottles, feathers, seals, bombs);
  `material_icon` (8 × 6 colours, each colour its own design: gem cuts, herbs, mushrooms, key bows …);
  `skill_icon` (18 skills, lit bevelled element frames); `status_icon` (20 × 16-px badges).
- **UI kit** (`procedural/_ui.py`, themes classic_blue / wood_gold / stone_iron / parchment, 9-slice friendly):
  `ui_panel` (window, dialog with bobbing next-arrow, tooltip, title banner, tab active/inactive), `ui_button`
  (rect / square / round; frames normal / hover / pressed / disabled), `ui_bar` (HP / MP / EXP / stamina / ATB, `fill`,
  `part` = bar / frame / fill), `ui_frame` (portrait, item slot, skill slot; normal / selected / locked),
  `ui_icon` (20 menu icons incl. cursor hand, colour or white `mono`). Gallery group "UI".
- `scripts/make_jrpg_pack.py` renders every variant to PNGs, sprite strips + `meta.json`, GIF previews and contact sheets;
  the rendered pack is in `deliverables/jrpg_pack/`.
- Builder attributes `GROUP` (gallery groups "Skill icons", "UI"), `FULL_BLEED` (QA accepts edge-to-edge art for
  tile-aligned effects, framed icons and UI) and `pivot(**params)` (stored as the asset pivot). Such builders are placed
  1:1 on their canvas (`source_pivot`), so saved assets keep exactly the drawn size; recipe replays do the same for art
  that touches the canvas edge.

### Changed
- Ground skills: textured, lit rock spikes (earth_spike / ice_field crystals), gradient meteor flash, thicker life-drain
  ribbons, faster lava/ice rendering (cached outline noise).

### Fixed
- `README.md` was 18 MB (one Motion Studio block repeated 10,840 times, title lost) — rebuilt.
- Chinese UI strings for all new builders and options; tests `tests/test_jrpg_assets.py`.

## [0.5.0] — 2026-11-26

Motion Studio becomes a production line for action frames, and gets a sprite editor.

### Added
- **Start from a description** (second start option): describe the character, generate **4 reference candidates**
  with Codex or local ComfyUI (text-to-image), pick one — it is locked as the reference. "Generate 4 more" with a
  change note. API `characters/from-description`, `…/reference-candidates`, `…/pick-reference`; job `reference_candidates`;
  CLI `animate describe | candidates | pick`.
- **Core set** walk (8 frames) · attack (8) · hit (4) with written motion briefs (en/zh); UI button and `animate core`.
- **One sheet per action in a fixed grid** (`processing/sheet.grid_for`: 8 → 4×2, 4 → 2×2, 5–6 → 3×2 …), following Pixel
  Atelier's proven 4×2 knight sheet. Prompts (template and Codex) ask for the grid; ComfyUI gets the reference repeated in
  the same grid.
- **Local sheet processing** (`artstudio/processing/sheet.py`): background removal → components assigned to grid cells →
  pseudo-pixel grid detection → **one sampling step per sheet** so the reference pose reaches the character height
  (default 64 px) → cleanup (binary alpha, background-coloured halo, stray specks, 1-px holes) → snap to the palette of the
  reference image → QA (empty cell, merged sprites across cells, size drift, border contact). Frames are placed on a fixed
  per-character canvas with the feet on one ground line (`ground`, or `ground_torso` for loops).
- **Automatic regeneration**: a sheet that fails QA is regenerated up to `settings.max_retries` times (default 2) with a
  note describing what failed; attempts are recorded on the asset. Batch budget defaults to actions × (1 + retries).
- Plan **settings** (character height, palette size, retries) in the Generate step; **Re-cut** an action at another
  height from its preserved sheet (`POST …/recut`, `Studio.recut_action`).
- **Sprite editor** (`web/sprite.js`), opened from the review step, the Library (✎ on a card) and the Animation editor:
  pixel inspector (click a pixel → coordinates, colour, usage count; recolour, delete, use colour, replace that colour in
  this frame / all frames, remove a colour; arrow keys walk pixels, Enter paints, Delete removes), pencil, eraser, picker,
  fill (Alt: global), line, rectangle (Shift: filled), selection with move / Alt-copy / copy-paste between frames / flip /
  clear, mirror frame, brush size 1–3, palette from the animation, two colours (X swaps), zoom / fit / pan, pixel grid,
  ground line + pivot, onion skin, playback, per-frame duration, duplicate / move / delete frames, undo / redo, Ctrl+S.
- **Patch layer**: hand edits are stored per frame (`patches/<fid>.png` + `_erase.png`, anchored to the pivot) over the
  processed frame (`frames_base/`). Reprocessing or re-cutting keeps them; a scale change flags them `stale`.
  API `POST …/pixels`, `…/pixels/clear`. Versions snapshot patches too.
- Tests: `tests/test_sprite_edit.py` (5) + new cases in `tests/test_actions.py` (regeneration, retry cap, core presets);
  Playwright covers the sprite editor and the description start.

### Changed
- `strip_layout` (auto/even-grid guessing) replaced by grid-based cutting; `action.layout` is now `grid CxR`.
- The mock provider builds a labelled test sheet from the knight sample in the requested grid.
- Review step: "Fine-tune…" → "Timing & events…"; new "✎ Edit pixels".

## [0.4.0] — 2026-11-26

Tools get names, Pixel Forge gets a live editor and six skill effects, and the UI gets a theme choice.

### Added
- **Names for the three tools:** Engine A → **Pixel Forge** (像素工坊), Engine B → **Motion Studio** (动作工作室),
  Engine C → **Asset Import** (素材导入) — in the UI, docs, skills and code comments. Older entries below keep the old names.
- **Pixel Forge editor** (`web/forge.js`): builder gallery with thumbnails, live animated preview (zoom, background,
  frame stepping), and controls for variant options, speed (0.25×–3×), loop, per-colour palette editing, hue /
  saturation / brightness, outline 0–3 px + colour, dithered glow 0–4 px + colour, flip, output scale 1×–4×; save to
  the library or save & export; reopen saved assets ("Saved in this project").
- **Edits are replayable** (`procedural/edits.py`): stored on the asset (`procedural.edits`) and recorded as engine calls.
  CLI: `artstudio procedural <builder> --edits '{...}'`. API: `/api/forge/builders`, `/api/forge/preview`, `/api/forge/thumb/<b>.png`.
- **Six skill effects** (64×64, 8 frames, colour variants): `heal`, `buff_aura`, `lightning_strike`, `shield_barrier`,
  `frost_nova`, `poison_cloud` (+ shared helpers `procedural/_fx.py`).
- `thickness` option for `sword_slash` and `lightning_strike`; builders declare `LOOP`.
- **Theme selector:** System / Dark / Light, remembered per browser; System follows the OS setting.
- Tests: `tests/test_forge.py` (6); Playwright covers the Forge editor (variant, speed, colours, outline, glow, save &
  export), the theme selector and the renamed navigation in English and Chinese.

### Changed
- Navigation: Home · Motion Studio · Pixel Forge · Asset Import · Library · Export; the former Procedural Studio is
  **More tools → Pixel documents** (recipes, layers, cels).
- `docs/engine-a-guide.md` → `docs/pixel-forge-guide.md`.

## [0.3.0] — 2026-11-26

Engine B becomes the character-animation engine; the UI becomes a guided flow.

### Added
- **Animate a character** (guided flow): Character (one reference image) → Actions → Prompts → Generate → Review & export.
- **Action plans** (`artstudio/actions.py`, `characters/<id>/action_plan.json`): preset actions (idle, walk, run, attack,
  combo, cast, dodge, dash, jump, hit, death, interact) or custom actions described in one line; frames, loop, facing.
- **Prompt writing**: Codex CLI reads the reference image and writes the character description + frame-by-frame poses
  + one strip prompt per action (`codex exec`, `artstudio/codex_cli.py`); built-in template fallback (English / Chinese).
  Everything is editable before generation.
- **Strip generation** — every frame of an action in one image, then sliced, aligned and stored as an animation:
  - Codex CLI (`codex app-server` built-in image generation, reference attached).
  - Local ComfyUI: the reference repeated across the strip and redrawn per pose (img2img, `sd-character-reference`).
  - Slicing falls back to an even grid (with a warning) when sprites are not separated.
- Redo a single frame from the review screen (action-aware frame prompt); export presets for Cocos / Godot / Phaser / PNG.
- Home page with three entry points (Animate character, Pixel assets, Import) and "Continue" for each character.
- API: `/api/action-presets`, `characters/from-reference`, `characters/<id>/reference`, `characters/<id>/plan[/prompts|/generate]`.
- CLI: `artstudio animate new|add|remove|show|prompts|generate`.
- Config: `codex_bin`, `codex_timeout` (env `ARTSTUDIO_CODEX`).
- Tests: `tests/test_actions.py` (13), `tests/fake_codex.py` (Codex CLI test double); Playwright test drives the whole guided flow.

### Changed
- Navigation: Home · Animate character · Pixel assets · Import · Library · Export; the expert tabs (Animation editor,
  Character details, Generation & workflows) moved under **More tools**.
- Jobs panel folds away when nothing is running, so it no longer covers buttons.
- Codex provider: resolves `codex.cmd` on Windows, configurable command, errors reported as generation errors.
- Selective frame regeneration works for custom actions (no preset template needed).

## [0.2.0] — 2026-11-26

Self-contained studio: no upstream checkouts, own pixel engine, bilingual UI.

### Added
- **Engine A**: own Python pixel engine (`artstudio/engine`) with Atelier's tool-call format. Atelier showcase recipes
  and reference renders replay pixel-identical.
- `artstudio draw`: run agent-written call lists (JSON array or JSONL, `"$DOC"` placeholder) without writing a builder.
- Builders `ice_spear` (ice / lightning / poison skill icon) and `hero_shrine` (96×96 Shrine of Heroes, animated
  braziers, banner colour).
- **Chinese / English** support: UI dictionary and language switch, localized server and CLI errors (`--lang`,
  `ARTSTUDIO_LANG`), per-project prompt language, Chinese README and Windows deployment guide.
- `docs/engine-a-guide.md` and `skills/procedural-builder-authoring` for authoring new Engine A assets.
- Encoding tests (`tests/test_encoding.py`): no locale-default I/O; full Chinese CLI flow under the C locale.
- 14 Pixel Atelier pipeline tests ported (`tests/test_spritepipe.py`).
- `VERSION`, `CHANGELOG.md`; README sections on features, usage and upstream projects.

### Changed
- Pixel Atelier code moved in as our own modules (`pipeline/spritepipe.py`, `prompts_zh_sheet.py`,
  `providers/codex_rpc.py`, `samples/knight/`) with MIT headers.
- Provider `atelier` replaced by `procedural` (always available). Config `atelier_bin` removed; `language` and
  `prompt_language` added. Workspace `atelier_home` → `engine_home`. Server route `/atelier` → `/document`.
- Schema `procedural.engine` accepts `"atelier"` (old assets) or `"artstudio-pixel"`.
- Engine A brush anchoring (`size // 2`) and inclusive `doc_region` rects now match Atelier exactly.
- `detect_background` treats a mostly transparent border as transparent (fixes false QA warnings on round icons).

### Removed
- `upstream/` git checkouts, Rust Atelier binary dependency, `scripts/build-atelier.*`, `start-pixel-atelier.*`.

### Fixed
- Crashes on Windows GBK / cp936 / cp1252 and POSIX C locales: every read, write and subprocess pipe is UTF-8;
  POSIX argv surrogates recovered; UTF-8-mode relaunch as a safety net.

## [0.1.0] — 2026-11-25

First Stage A (offline) implementation of SPECIFICATION.md.

### Added
- Unified studio: Library, Character, Animation, Procedural, Import & Processing, Generation and Export workspaces.
- Providers: Atelier (Rust binary via MCP/CLI), ComfyUI (primary AI provider), External asset import, Mock, Codex (optional).
- ComfyUI client (`/object_info` validation, upload, `/prompt`, WebSocket progress, history, cancel) and bundled
  workflow templates (unverified).
- Offline mock ComfyUI server with failure scenarios (fail, timeout, disconnect, slow).
- Asset manifests with JSON schemas, preserved source frames, versions; group normalization; deterministic QA;
  job queue with budget, cancel, retry, resume.
- Exports: frames, sheet, atlas, GIF/APNG, JSON, Cocos Creator plist, Phaser/PixiJS, Godot helper, ZIP.
- Builders: potion, chest, chest_open, fireball, sword_slash. Proof-of-concept deliverables.
- Windows start script and deployment guide; `AGENTS.md`, `DEVELOPMENT_PROGRESS.md`.

### Known limitations
- Stage B (real ComfyUI inference) not run. AI generation is mock-tested only.

[Unreleased]: #unreleased
[0.8.1]: #081--2026-11-27
[0.8.0]: #080--2026-11-27
[0.7.0]: #070--2026-11-27
[0.4.0]: #040--2026-11-26
[0.3.0]: #030--2026-11-26
[0.2.0]: #020--2026-11-26
[0.1.0]: #010--2026-11-25
