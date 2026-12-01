# Asset sources and linked assets (asset manager, P2)

Third-party art lives **only** under `assets_local` (git-ignored). The studio never copies it into a project: a project
keeps a small **link** per asset, and the frames are a cache that exists only while the source is mounted.

## Ownership

| ownership | stored in the project | when the source is unplugged |
|---|---|---|
| `owned` — generated, Pixel Forge, imported own files, edited copies | `projects/<pid>/assets/<aid>/` (manifest + frames) | unchanged |
| `linked` — an item of a mounted source | `projects/<pid>/links/<aid>.json` (source_id, item_id, options, fingerprint, name, tags, status) | hidden from every list, search, UI and agent; the frame cache `<workspace>/cache/linked/<pid>/<aid>/` is deleted |

Plug the source back in and the linked assets reappear (the cache is rebuilt from the source). Characters created from
a source carry `source_id` and are hidden the same way. Backups skip `cache/`.

Linked assets are **read-only** (`linked_readonly`): tags, name and review status may change (kept in the link
record), but frame edits need an **editable copy** — `artstudio assets fork --project P --asset A` creates an owned
asset with `derived_from` (source, item, original asset id). An owned copy of non-redistributable art stays in your
project: do not publish it.

`import_pack(..., link=False)` / `packs import --copy` makes an owned copy, allowed only for sources whose descriptor
says `"redistributable": true` (e.g. PVFX Foundry, CC0).

## Sources

A source = a folder + a descriptor. Built-in descriptors (`artstudio/assets/descriptors/`): `tiny-rpg`,
`craftpix-dungeon`, `pvfx-foundry`, `craftpix-base`. Your own: put a `source.json` in
`<assets_local>/sources/<dir>/` or `<assets_local>/packs/<dir>/`:

```json
{"id": "my-icons", "title": "My icons", "adapter": "image_folder", "license": "mine", "redistributable": true,
 "config": {"tags": ["icon"], "cell": [16, 16]}}
```

Adapters (no pack-specific code; names and tags come from `config`):

| adapter | layout |
|---|---|
| `image_folder` | every PNG/GIF/WebP is an item; optional `cell` cuts strips; folder names become tags |
| `character_strips` | one folder per character, `<Char>_<Action>.png` strips (Tiny RPG shape) |
| `tiled_tmx` | tilesets, fixed-cell animated props, Tiled `.tmx` scenes (Craftpix dungeon shape) |
| `effect_frames` | `pack.json` + per-effect grid manifests (PVFX shape) |
| `layered_character` | a base body for generators (Character Kit); no items |

A source is **mounted** when its folder exists and its adapter recognises the layout. The UI pack browser, `assets
sources` and agents see mounted sources only; `assets sources --all` shows the others with install hints.

Pixel Forge builders declare `REQUIRES_SOURCES` (Character Kit → `craftpix-base`) and are hidden while a required
source is missing.

## Commands (op table → CLI, `POST /api/ops/<name>`, MCP next)

```bash
python -m artstudio assets sources [--all]
python -m artstudio assets link   --project P --source tiny-rpg --tags soldier          # linked (default)
python -m artstudio assets search [--project P] [--tags spell fire] [--source pvfx-foundry] [--ownership linked] [--source-items]
python -m artstudio assets show   --project P --asset A
python -m artstudio assets fork   --project P --asset A [--name "..."]
python -m artstudio assets migrate --project P                         # report: copied pack items -> links
python -m artstudio assets migrate --project P --confirm --i-am-human  # do it (copied frames -> <workspace>/tmp/trash)
```

`migrate` converts pack items copied into a project before 0.10 into links, keeping the asset ids; assets whose
frames were edited stay owned.
