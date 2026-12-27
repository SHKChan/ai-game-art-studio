# AGENTS.md — persistent instructions for agents working on AI Game Art Studio

Read this first, then `SPECIFICATION.md` (authoritative requirements) and `DEVELOPMENT_PROGRESS.md` (current state).

## Project facts

- **What it is:** local-first 2D game art studio with four tools (use these names everywhere; never "Engine A/B/C"):
  - **Pixel Forge** (像素工坊) — own pixel engine + builders + live editor. Code: `artstudio/engine`, `artstudio/procedural`.
  - **Motion Studio** (动作工作室) — character animation via Codex CLI or ComfyUI. Code: `actions.py`, `web/wizard.js`.
  - **Asset Import** (素材导入) — import/clean/align existing art. Code: `processing/`, `Studio.import_file`; installed
    third-party packs: `artstudio/packs/`, `Studio.import_pack`, `web/packs.js` (see docs/asset-packs.md).
  - **Remix** (改造台) — new assets from existing ones: step chains, looks, AI redraw, 3D turnaround. Code: `remix.py`
    (pure picture steps, one `OPS` table), `remix_service.py`, `prop3d.py`, `mesh3d.py`, `web/remix.js`.
  User-facing overview: `README.md` / `README.zh-CN.md`.
- **Version:** `VERSION` (currently 0.11.0). History: `CHANGELOG.md`.
- **Based on (MIT):** Atelier (marmikshah/atelier @ 8ac6adf) — call format re-implemented in `artstudio/engine`;
  Pixel Atelier (jinxingtaire/pixel-atelier @ 15d199f) — code moved into `artstudio/pipeline`, `prompts_zh_sheet.py`,
  `providers/codex_rpc.py`, `samples/knight`. Neither is a dependency any more; do not re-add them as checkouts.
- **Status:** Stage A (offline) done, 84 tests. Stage B (real ComfyUI) **not run** — never claim it passed.
- **Owner policy:** the owner allows rewriting and reorganising any code. Translation scope is UI, CLI/API messages,
  prompts, README and deployment guide only.

## Ground rules

1. **Never fabricate.** Do not invent API capabilities, generated artwork, test results or integrations. A test is
   "passed" only if it was executed in this session and the output was read. Record what you ran.
2. **Mock ≠ real.** Anything produced by `MockGenerationProvider` or `mock_comfyui/` is a TEST FIXTURE. It must carry
   `provider.is_test_fixture = true` and must never be described as AI-generated art. Stage B (real ComfyUI) is not
   passed until `scripts/production_smoke_test.py` passes on a real server *and* a human reviews the art.
3. **No placeholder art to hide failures.** If a provider is unavailable, report it as unavailable; never substitute
   another technology silently.
4. **Self-contained repo.** No vendored git checkouts. Code derived from Atelier/Pixel Atelier keeps its MIT notice
   (file header + THIRD_PARTY_NOTICES.md). Keep `samples/knight` (demo-only art) and `tests/fixtures` attributed.
5. **Do not modify unrelated projects** (e.g. sibling `vibe-game/`).
6. **Generated assets stay out of the source tree** (workspace dir; `deliverables/` holds curated POC outputs only).
7. **Paid / remote generation needs an explicit budget** for unattended batches (`budget=N`). Prefer reduced tests
   (one direction, one action) before batches.

## Generators, connections, environments (v0.10, docs/workbench.md)

- **Every generator call goes through `FlowControl.call`** (`artstudio/flow.py`): prompt rules, daily limits, trace, ledger. Never
  call `prov.generate` for AI pictures elsewhere. Resolve generators with `Studio._generator(stage, …)` (`auto`, `profile:<id>`).
- Branch on `prov.family == "comfyui"` / `prov.grid_reference`, never on the id: there can be several servers.
- **Keys** live only in `artstudio/secrets.py` storage. Never log, return, trace or write them anywhere else; never send a stored
  key to a changed host.
- **Permissions:** installs, settings, limits, releasing held jobs, reviews and purging are ops with `perm=` (`flow.AGENT_RIGHTS`); off by
  default, only the person switches them (`FlowControl.update` refuses `agent` from an agent). Keys, executables, folders and
  download servers are never for agents. Decisions by an agent are stored with `by: agent`.
- **Every changing UI route needs an op** (`ops_studio.py`) or a reason in `UI_ONLY`; `tests/test_easy.py` checks it.
- Easy AI page: `easy.py` (setup, draw, keep, `explain`), `easy_words.py` (word list, prompts), `web/easy.js`, `web/view3d.js`. Texts there
  use plain words; professional names only in "How was this made?". New failure → add a rule to `easy.RULES` with a fix.
- Live view: providers write `ctx.live*` (never stored); `monitor.py` reads it; `web/live.js`.
- Skill composer: `skill.py` (`META` where a builder aims, `RECIPES`, `render`), `web/skills.js`, docs/skills.md.
- `artstudio/envs/`: fixed argument lists; steps must stay idempotent. A real install was tested on Linux (CPU) with ComfyUI 0.50;
  the Windows branches (`taskkill`, `tasklist`, `Scripts/python.exe`) are **not yet run on Windows**.
- New remix step: function + `OpDef` in `remix.py` (labels en + zh); UI, CLI and MCP pick it up. Grow the canvas instead of cutting.

## Using the studio as an agent (MCP)

- If MCP tools named `studio_guide`, `forge_*`, `char3d_*` … are available, use them: call `studio_guide` first. The
  first call starts the studio (`<workspace>/run/studio.json`); give the person the `studio_open_ui` address when
  something waits for review. Otherwise use the same ops through the CLI (`python -m artstudio <group> <command>`).
- Server: `artstudio/mcp/` (stdlib JSON-RPC over stdio → `/api/agent/ops/<name>` with the per-process agent token).
  Tool table = `artstudio/ops.py` (`mcp=True`, not human-only); agent guide text = `artstudio/agent_guide.md` (keep it in
  step when ops change). Registration: `.mcp.json` (this repo), `python -m artstudio mcp install` (user level). See docs/mcp.md.
- Pixel Forge redo: `Studio.forge_redo` rebuilds in place and keeps a **full** version first (`Workspace.snapshot_asset
  (full=True)`); restore refuses versions whose source frames are gone. Review inbox for assets: `Studio.request_review`,
  `asset_review_queue`, `wait_for_review`; accepting is human-only (`review decide`, UI).

## Architecture in one paragraph

Pixel Forge is `artstudio/engine` (own pixel engine, Atelier-compatible call format; builders in `artstudio/procedural`).
`artstudio.service.Studio` is the single entry point used by the HTTP server (`artstudio/server/app.py`), the CLI
(`artstudio/cli.py`) and job handlers (`artstudio/jobs.py`). Providers (`artstudio/providers/`) report runtime
availability. All image assets are manifests (`artstudio/schema/asset.schema.json`) with an `animation` block;
source frames are preserved (`frames_src/`), processed frames (`frames/`) are reproducible from
`processing.normalize`. Processing lives in `artstudio/processing/frames.py` (shared by pixel and HD modes), QA in
`artstudio/qa/`, exports in `artstudio/export/`. UI: `artstudio/web/` (vanilla ES modules, no build step, strict CSP).

## Motion Studio — character animation (guided flow)

- Flow: reference (uploaded image **or** description → `generate_reference_candidates` → `pick_reference`) → action plan →
  prompts → **one sheet per action in a fixed grid** → local cutting/cleanup → animation asset → review / sprite editor →
  export. UI: `artstudio/web/wizard.js`; sprite editor: `artstudio/web/sprite.js`; home: `home.js`.
- Plan: `artstudio/actions.py`, stored at `characters/<cid>/action_plan.json` with `settings` (target_height 64,
  palette_size 32, max_retries 2). Action ids are `[a-z0-9_]`. Presets come from `animation.TEMPLATES`; the core set is
  `actions.CORE_ACTIONS` (walk, attack, hit). Each action has `cols`/`rows` (`processing.sheet.grid_for`).
- Prompts: `write_prompts(method="codex")` runs `codex exec` read-only with the reference image and expects JSON
  (`codex_cli.extract_json`); `method="template"` is the offline fallback. Never silently swap one for the other.
- Generation: `Studio.generate_action`. Codex → `codex app-server` image bridge (`providers/codex_rpc.py`); ComfyUI →
  `strip_reference` (reference repeated in the grid) + img2img; mock → labelled fixture sheet built from the knight sample.
  The sheet goes through `processing/sheet.process_sheet` (cells, ONE sampling step per sheet, cleanup, reference
  palette, QA). QA `retry` → regenerate up to `max_retries` (not for fixtures). Placement: `normalize_group` with a
  fixed canvas/pivot from `Studio.action_canvas` and anchor `ground` / `ground_torso`.
- Sprite editor saves whole frames to `POST …/pixels`; `animation.save_frame_edits` stores the diff to `frames_base/` as
  `patches/<fid>.png` + `_erase.png` anchored to the pivot. `reprocess` / `recut_action` re-apply patches (stale when the
  effective scale changes). Any new frame-writing code must keep `base_file` and re-apply patches.
- Codex is located by `codex_cli.resolve` (`codex_bin` / `ARTSTUDIO_CODEX` / PATH, incl. `codex.cmd`). The prompt goes
  on **stdin**, never argv (Windows quoting + Chinese text). Tests use `tests/fake_codex.py` via
  `ARTSTUDIO_CODEX="<python> <abs path>/tests/fake_codex.py"`; that double is not art and must never ship as output.
- Batch generation is job kind `batch_actions` and always has a budget (default = actions × (1 + retries)).

## 3D character pipeline (char3d)

- Read **docs/char3d-pipeline.md** first; the owner's SOP is docs/char3d/CONCEPT_TO_3D_PIPELINE.md (Reference-First
  for any new weapon / action keyframes; clean four-view without black outlines).
- Code: `artstudio/char3d/` (graph, pipeline state, service, runners), ops in `artstudio/ops.py` (CLI + HTTP + MCP from
  one table — add capabilities there, never only in one surface).
- The owner's scripts in `char3d/blender/` and `char3d/tools/` are kept as-is; change only paths/arguments and note it.
  `blender/vendor/` is third-party MIT code: do not edit (re-vendor from upstream instead).
- **Approvals are human decisions**: never call `char3d review --i-am-human` / `char3d_review` as an agent. Agents read
  `char3d queue --status rejected`, apply `suggested_rerun`, then `char3d rerun`.
- Tests use `tests/fake_blender.py` (ARTSTUDIO_BLENDER / `blender_bin`) and a stubbed Pixal3D call; their outputs are
  fixtures. Real Blender 5.3 + ComfyUI runs happen only on the production PC.

## UI structure

- Shell (P4, `web/app.js`): left nav **Review** (start page = review inbox) · **Characters** (Board · Motion Studio ·
  Character details · Animation editor) · **Pixel Forge** (Forge · Pixel documents) · **AI easel** (Draw · Picture to 3D · Live dashboard) · **Remix** (Remix · 3D turnaround) · **Asset manager**
  (Library · Asset Import · Trash & disk space) · **AI flow** (Overview · Queue & runs · Profiles & rules · Agent access · Generation & workflows) ·
  **Export**, bottom **Agent activity** and **System & settings** (Health & settings · Environments · Connections · Settings).
  `SECTIONS` maps sections to sub-menu tabs; every tab keeps its `<section id="tab-…">` and render function;
  `showTab(name, opts)` still works (`home` → `inbox`). Top bar: project, Ctrl+K palette (`web/palette.js`), three
  health dots (ComfyUI / Blender / Codex, `web/system.js`). The human only looks, judges and manages resources.
- Review (`web/review.js`): inbox from `review_queue` (3D gates + assets grouped by request into batches), the
  four-direction G3 view (shared clock, integer zoom, overlays, click-to-pin annotations, reason codes from
  `review_get.rework`), G1/G2/G4 image gallery, batch accept view (`asset_decide`). Keys A / R / J / K / space / ←→ / 1–4.
  Decisions go through `/api/ops/char3d_review` / `asset_decide` (human). Board: `web/board.js` (`char3d_list`).
  Agent activity: `web/activity.js` (jobs carry `by` = human / agent / studio, set by `jobs.ACTOR`).
- UI tests: `tests/ui_playwright.py` (whole flow, empty workspace) and `tests/ui_review_playwright.py` (self-contained:
  seeds fixtures with `tests/seed_review_demo.py`, starts the studio in-process, screenshots dark/light × en/zh) and
  `tests/ui_easy_playwright.py` (AI easel, 3D view, live, skills, agents) and `tests/ui_workbench_playwright.py` (library, remix, connections, AI flow, settings, environments; every page at three widths).
- Theme: System / Dark / Light (`#themeSelect`, localStorage `artstudio.theme`). Use CSS variables, never hard-coded
  colours, so both themes work; check new screens in both.
- Pixel Forge editor: `web/forge.js` → `POST /api/forge/preview` (throw-away engine home, frames as data URLs) and
  `GET /api/forge/thumb/<builder>.png` (cached). Quick edits live in `artstudio/procedural/edits.py`: colour edits rewrite
  the builder's `doc_palette` call before painting; speed/outline/glow/flip/scale are appended engine calls, so the
  saved recipe replays the edited asset exactly (`tests/test_forge.py`). Add new edit kinds the same way.
- Keep new user-facing features inside the guided flow first; add expert controls to the advanced tabs.
- There is no floating jobs dock any more: jobs show in Agent activity (and the nav dot while something runs).
- Pixel Forge: save / redo / versions sit in a sticky bar at the top of the right column; `openInForge(asset)` loads a
  saved recipe (Library ↻, animation editor) and "↻ Redo this asset" calls `forge_redo` (replace) on it.

## Development standards

- Python ≥ 3.10, dependencies limited to Pillow + numpy (stdlib for HTTP/WebSocket/JSON). Add a dependency only
  with a strong reason and update `requirements.txt` + `pyproject.toml`.
- Type hints on public functions; validate inputs at boundaries (schemas, `StudioError` for user errors).
- Paths from users/UI go through `util.safe_join`; IDs through `check_id`. Subprocesses: fixed argument lists, never
  `shell=True`. The only executables a person can set in the UI are those in `settings.py` (type `exe`: existing file, name checked).
- JSON writes are atomic (`util.write_json`). Every user-visible edit to an asset snapshots a version.
- Alignment rules (do not break): one scale per animation group; no per-frame bbox fitting or centring; keep
  intentional vertical motion (airborne frames); expand canvas instead of cropping weapons/effects.
- Pixel mode = nearest/integer/binary alpha/optional palette. HD mode = Lanczos (premultiplied), partial alpha, no
  forced quantization. Never convert HD art to pixel art unless explicitly requested.
- Deterministic QA and visual (probabilistic) review are separate fields; never mark visual consistency from
  technical checks.
- Logging: `logging.getLogger("artstudio.<area>")`, key=value style, to stderr. CLI prints JSON to stdout.
- **Encoding:** every file read/write and subprocess pipe states `encoding="utf-8"` (tests/test_encoding.py enforces it).
  Never rely on the locale (Windows GBK/cp936/cp1252).
- **Bilingual (en / zh-CN):** UI strings are English literals; add the Chinese text to `artstudio/web/i18n.js` (exact-text
  dictionary; dynamic strings via `ZH_PATTERNS`). The v0.10 pages write both languages in place: `L('Save', '保存')`, server
  records carry `label` / `label_zh` (`pick(x, 'label')`). Mark user data with `data-no-i18n`. Server/CLI errors: raise
  `StudioError(msg, code=...)` and add the code or an English-template regex + Chinese text to `artstudio/i18n.py`.
  Prompts: English default; Chinese variants in `artstudio/prompts.py` (`build_*_prompt(language=...)`).
  Agent-facing docs/skills stay English; user docs have `.zh-CN.md` versions.

## Commands

```bash
python scripts/run_tests.py                       # all tests (engine, pipeline, encoding, mock ComfyUI, server, CLI)
python -m artstudio serve --port 8870             # web studio
python tests/ui_playwright.py                     # UI test of the whole guided flow; start the studio first with an EMPTY
                                                  # workspace and ARTSTUDIO_CODEX="<python> tests/fake_codex.py"
python demo/build_poc.py                          # rebuild proof-of-concept deliverables
python mock_comfyui/server.py --port 8188 [--scenario ok|fail|timeout|disconnect|slow]
python scripts/make_workflow_templates.py         # regenerate bundled ComfyUI templates
python scripts/production_smoke_test.py --comfy URL --checkpoint FILE   # Stage B only, real server
```


## Adding things

- **Procedural asset / builder**: follow **docs/pixel-forge-guide.md** (call list via `artstudio draw`, or a builder module with
  `DESCRIPTION`, `PARAMS`, `ASSET_TYPE`, `build()`; register in `procedural/__init__.py`; add to tests; look at the contact
  sheet; add the Chinese description to i18n.js). Skill: `skills/procedural-builder-authoring`.
- **Engine tool**: add `t_<tool>` in `artstudio/engine/tools.py` using Atelier's argument names where one exists; test it in
  `tests/test_engine.py`; Atelier showcase recipes in `tests/fixtures/showcase` must keep replaying pixel-identical.
- **Provider**: subclass `providers.base.Provider`, implement `status/capabilities/generate`, register in
  `providers/__init__.py`, add mock-based tests. Mark results with `is_test_fixture` when not real.
- **Workflow template**: prefer importing (UI/CLI). Bundled ones are generated by `scripts/make_workflow_templates.py`
  and must stay `unverified` until Stage B evidence exists.
- **Tags**: English only, normalised on save (`artstudio/tagging.py`). A new builder **must** get an entry in
  `BUILDER_TAGS` (a test checks every builder): scenery words (`scenery`, `dungeon` …), monster words (`monster`,
  `enemy`), skill words (`skill`/`spell` + element + role). Use the vocabulary in docs/asset-packs.md before inventing one.
- **Asset pack / source**: a `source.json` inside the pack folder (templates for known packs: `artstudio/assets/templates/`,
  matched by fingerprint; the owner chooses template / manual / ignore — never write one for them) for a
  generic adapter in `artstudio/assets/adapters/` — add an adapter only for a new *layout*, never per pack. Recognise
  the ZIP in `scripts/setup_asset_packs.py`, test with synthetic fixtures (`tests/test_packs.py`, `tests/test_sources.py`).
  Pack art lives only in `assets_local/` (git-ignored); never commit non-redistributable art (Zerie, Craftpix).
  Pack items are added to projects as **links** (no frames in the project); see docs/asset-sources.md. Never run
  `assets migrate --confirm --i-am-human` yourself — it is the owner's decision.
- **Schema change**: bump the schema version, add a migration step in `Workspace.migrate`, update `docs/asset-schema.md`.

## Versioning and changelog

- Version lives in three places that must match: `VERSION`, `pyproject.toml` (`version`), `artstudio/__init__.py`
  (`__version__`). `tests/test_core.py::VersionTests` checks this.
- Semantic versioning while < 1.0: new feature or breaking change → bump minor (0.x.0); fixes/docs only → patch.
- Every user-visible change goes under `## [Unreleased]` in `CHANGELOG.md` (Added / Changed / Removed / Fixed).
  On release, rename it to `## [x.y.z] — YYYY-MM-DD`, bump all three version strings, and commit.
- If a user-facing feature changes, update both `README.md` and `README.zh-CN.md` (feature table, builder table, CLI).

## Gotchas (learned the hard way)

- **Git:** commit locally only unless the owner asks to push. End commit messages with the attribution lines the session
  provides. When copying the repo between machines with tar, **always exclude `.git`** — an earlier transfer overwrote
  the device repo's `.git` and it had to be rebuilt.
- **Deleting files on the owner's machine** needs explicit delete permission; batch deletions into one request.
- **Tests under the C locale** must still pass (`LC_ALL=C python scripts/run_tests.py`); Chinese CLI args arrive as
  surrogates there and are fixed by `cli._fix_arg`.
- **UI is CSP-strict** (no `unsafe-eval`): Playwright `wait_for_function` fails; use `expect(locator)` instead.
- **Builder QA:** keep art 1–2 px off the canvas edge, or QA reports `source_clipped`. A transparent border is expected
  for round icons (`detect_background` handles it). Tile-aligned ground skills and framed icons declare `FULL_BLEED`
  (bool, or a function of the params) and QA accepts edge contact for them.
- **Engine writes:** `Engine.run`/`replay` run in batch mode (`with eng.batch():`) and flush once; `call()` outside a
  batch still saves immediately. Tools that touch the store on disk are listed in `DISK_TOOLS` (flush first). File
  renames go through `document._retry` because Windows antivirus briefly locks new files (WinError 5).
- **Character kit:** class presets are outfit dicts in `charkit/presets.py`; synthesised actions live in `bow.py`
  (`Bow_Attack`), `cast.py` (`Cast_Spell`, used for a preset's `Sword_Attack` via `presets.ATTACK`) and `skeleton.py`
  (`Summon_Rise`, bone body, shield). Outfit `stiff` re-times actions (`charkit.stiffen` / `STIFF_POSES`). The Craftpix
  base and anything rendered from it stay in git-ignored `assets_local/` — never commit them.
- **Pixel Forge parity:** brushes anchor at `size // 2`; `doc_region` rects are inclusive `[x0,y0,x1,y1]`; ellipses use
  Atelier's +0.5 inflation. Changing any of these breaks `tests/fixtures/showcase` replay.
- **New builder checklist:** module in `artstudio/procedural/` (`DESCRIPTION`, `ASSET_TYPE`, `PARAMS`, optional `LOOP = True` (or a function of the params),
  `GROUP` (gallery group), `FULL_BLEED`, `pivot(**params)`,
  `build()`; paint by **palette index** so Forge recolouring works; params with `min`/`max`/`step` become sliders, `enum`
  becomes chips), register in `_NAMES`, add `(frames, size)` to `PixelForgeTests` in `tests/test_integration.py`, add the
  Chinese description to `artstudio/web/i18n.js`, add a row to both READMEs, add a CHANGELOG entry, look at the contact
  sheet yourself. Keep 2 px clear of the canvas edge or QA reports `source_clipped`. Shared effect helpers: `procedural/_fx.py`.
- **Third-party art that cannot be redistributed** (the Craftpix base packs for `character_kit`) lives in git-ignored
  `assets_local/`; never commit it or anything exported from it. Tests that need it skip when it is absent.
- **Never edit `vibe-game/`** (sibling project in the same parent folder).

## Keep DEVELOPMENT_PROGRESS.md current

After each milestone record: what was completed, what was verified (command + result), decisions, blockers, and
remaining tasks. Use the labels *implemented*, *mock-tested*, *offline-tested*, *production-verified*.
