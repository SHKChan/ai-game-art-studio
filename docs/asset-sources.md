# Asset sources and linked assets (asset manager, P2)

Third-party art lives **only** under `assets_local` (git-ignored). The studio never copies it into a project: a project
keeps a small **link** per asset, and the frames are a cache that exists only while the source is mounted.

## Ownership

| ownership | stored in the project | when the source is unplugged |
|---|---|---|
| `owned` — generated, Pixel Forge, imported own files, edited copies | `projects/<pid>/assets/<aid>/` (manifest + frames) | unchanged |
| `linked` — an item of a mounted source | `projects/<pid>/links/<aid>.json` (source_id, item_id, options, fingerprint, name, tags, status) | hidden from every list, search, UI and agent; the frame cache `<workspace>/cache/linked/<pid>/<aid>/` is deleted |

Plug the source back in and the linked assets reappear: listings show them at once (without frames, `"cache":
"pending"`) and a background job (`materialize_links`) rebuilds the caches; opening one asset builds its cache
immediately. Caches keep no version history. Characters created from
a source carry `source_id` and are hidden the same way. Backups skip `cache/`.

Linked assets are **read-only** (`linked_readonly`): tags, name and review status may change (kept in the link
record), but frame edits need an **editable copy** — `artstudio assets fork --project P --asset A` creates an owned
asset with `derived_from` (source, item, original asset id). An owned copy of non-redistributable art stays in your
project: do not publish it.

`import_pack(..., link=False)` / `packs import --copy` makes an owned copy, allowed only for sources whose descriptor
says `"redistributable": true` (e.g. PVFX Foundry, CC0).

## Sources

A source = a folder under `assets_local` + its descriptor **`source.json` inside that folder** (no pack data in the
repo). Folders scanned: sub-folders of `<assets_local>/packs` (or `ARTSTUDIO_PACKS_DIR`), `<assets_local>/sources` and
`<assets_local>` itself (except `packs`, `sources`, `_*`, `.*`), plus `ARTSTUDIO_CHARKIT_DIR` when set.

A folder **without** `source.json` is *unrecognised*: nothing from it is shown, and the user picks one of three actions
(Asset Import → Asset packs, or the CLI — all three are human decisions):

| choice | what happens |
|---|---|
| **Use template** (offered when a template matches) | `artstudio/assets/templates/<id>.json` is written as the folder's `source.json` |
| **Fill in manually** | id, title, adapter, licence, redistributable, adapter `config`; the studio checks that the adapter reads the folder and finds items before saving |
| **Ignore** | a `.artstudio-ignore` file is written; delete it (or `assets ignore --undo`) to see the folder again |

Templates match by fingerprint files (`match.all` / `match.any`): `tiny-rpg`, `craftpix-dungeon`, `pvfx-foundry`,
`craftpix-base`, `character-pack`. The installers (`scripts/setup_asset_packs.py`, `scripts/setup_character_base.py`)
apply the template themselves as part of installing.

The Character Kit finds its base body through the source that `provides` `craftpix-4dir-base` (any folder name);
`ARTSTUDIO_CHARKIT_DIR` still overrides, and `<assets_local>/craftpix-base` remains the default install location.

Example hand-written `source.json`:

```json
{"id": "my-icons", "title": "My icons", "adapter": "image_folder", "license": "mine", "redistributable": true,
 "config": {"tags": ["icon"], "cell": [16, 16]}}
```

Adapters (no pack-specific code; names and tags come from `config`):

| adapter | layout |
|---|---|
| `image_folder` | every PNG/GIF/WebP (or `extensions`) is an item; optional `cell` cuts strips; folder names become tags |
| `character_strips` | one folder per character, `<Char>_<Action>.png` strips (Tiny RPG shape) |
| `tiled_tmx` | tilesets, fixed-cell animated props, Tiled `.tmx` scenes (Craftpix dungeon shape) |
| `effect_frames` | `pack.json` + per-effect grid manifests (PVFX shape) |
| `layered_character` | a base body for generators (Character Kit); no items |

A source is **mounted** when its folder has a valid `source.json` and the adapter recognises the layout. The UI pack
browser, `assets sources` and agents see mounted sources only; `assets sources --all` also shows unrecognised folders
and templates not installed yet.

Pixel Forge builders declare `REQUIRES_SOURCES` (Character Kit → `craftpix-base`) and are hidden while a required
source is missing.

## Commands (op table → CLI, `POST /api/ops/<name>`, MCP next)

```bash
python -m artstudio assets sources [--all]                                   # --all: + unrecognised folders, not installed
python -m artstudio assets use-template --folder packs/tiny-rpg --i-am-human   # 1) apply the matching template
python -m artstudio assets describe --folder packs/my-icons --descriptor '{"id":"my-icons","title":"My icons","adapter":"image_folder"}' --i-am-human
python -m artstudio assets ignore --folder notes --i-am-human                  # 3) ignore (--undo to show again)
python -m artstudio assets templates                                           # templates + adapter help
python -m artstudio assets link   --project P --source tiny-rpg --tags soldier          # linked (default)
python -m artstudio assets search [--project P] [--tags spell fire] [--source pvfx-foundry] [--ownership linked] [--source-items]
python -m artstudio assets show   --project P --asset A
python -m artstudio assets fork   --project P --asset A [--name "..."]
python -m artstudio assets migrate --project P                         # report: copied pack items -> links
python -m artstudio assets migrate --project P --confirm --i-am-human  # do it (copied frames -> <workspace>/tmp/trash)
```

`migrate` converts pack items copied into a project before 0.10 into links, keeping the asset ids; assets whose
frames were edited stay owned.
