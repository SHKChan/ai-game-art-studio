# MCP: agents use the studio by themselves

**Everything the pages can do is a tool** (v0.11): assets, frames and pixels, Pixel Forge, skill composer, remix, drawing, 3D, characters,
jobs, AI flow, settings, environments, export. The page *AI flow → Agent access* shows the setup text for Claude Code, Codex and Cursor,
the list of operations and these switches:

| Permission | Default | Covers |
|---|---|---|
| delete | on | assets and projects to the trash (can be restored) |
| run | on | start / stop ComfyUI |
| install | off | install ComfyUI / TripoSR, download models |
| settings | off | settings, AI flow, limits, connections, asset sources; release held jobs, resume the queue |
| review | off | approve / reject in place of the person (stored as `by: agent`) |
| purge | off | delete for good |

Never for agents: reading or setting keys, choosing programs, folders or download servers, changing these switches.

**Small tool limit** (e.g. Cursor): add `--tools core` (or `ARTSTUDIO_MCP_TOOLS=core`): 34 tools, the rest through `studio_tools` (search) and
`studio_call` (run).

Tell an agent "AI Game Art Studio is available locally" and it can attach the tools, start the studio and work; the
person only reviews in the UI. Status: **implemented, offline-tested** (JSON-RPC handshake, tools, images, agent
channel, install files). Not yet tried in a real Claude Code / Codex session on the PC.

## Make it visible to the agent

| Where the agent runs | What to do |
|---|---|
| Claude Code opened in this repository | nothing: `.mcp.json` is found automatically (approve it once) |
| Claude Code / Codex in any other folder | `python -m artstudio mcp install --client claude\|codex\|all` (user level) |
| Undo | `python -m artstudio mcp uninstall [--client ...]` |
| Check | `python -m artstudio mcp status` (registrations + whether the studio runs), `mcp tools` (tool names) |

`install` uses `claude mcp add-json --scope user` when the `claude` CLI is on PATH, otherwise it edits `~/.claude.json`
(`mcpServers`, backup `*.artstudio-backup`). For Codex it writes a marked `[mcp_servers.ai-game-art-studio]` table to
`$CODEX_HOME/config.toml` (default `~/.codex`) with `tool_timeout_sec = 3700` so `wait_for_review` can block; the
exact Codex keys were not checked against a live Codex here — run `codex mcp list` after installing.
The registered command is the repo's `.venv` Python (or the one that ran `install`) with `PYTHONPATH=<repo>`;
`ARTSTUDIO_WORKSPACE` / `ARTSTUDIO_ASSETS_LOCAL` / `ARTSTUDIO_CONFIG` set at install time are kept.

## How it works

```
agent ──stdio JSON-RPC──▶ python -m artstudio.mcp ──HTTP /api/agent/ops/<name> (bearer token)──▶ web studio
                          (tool table = artstudio/ops.py)                                          (owns workspace + jobs)
```

- **One tool table.** Tools are the ops in `artstudio/ops.py` with `mcp=True`; the same entries are CLI commands
  (`artstudio <group> <command>`) and HTTP `/api/ops/<name>`. Decisions of a person (approvals, accepting assets, source
  descriptors, picking a reference) are listed only after the matching permission is on.
- **Auto-start.** On the first tool call the server reads `<workspace>/run/studio.json` (url, pid, agent token, written
  by `serve`); if no studio answers it starts `python -m artstudio serve --auto-port` in the background (own process
  group, log `<workspace>/run/studio.log`, `.env` applied like start.ps1) and reuses it afterwards. The studio keeps
  running after the agent session ends. The first result says where it started.
- **Agent channel.** `/api/agent/*` needs `Authorization: Bearer <agent_token>` (new per studio process, only in
  `run/studio.json`) and refuses requests carrying an `Origin` header; calls there are never human decisions.
- **Images.** Results with `images` (PNG data URLs) come back as MCP image content: `forge_preview`, `forge_create /
  forge_redo / asset_restore preview=true`, `asset_preview`, `review_get images=true`. Frames are laid side by side
  with integer nearest-neighbour scaling.
- **Guide + prompts.** `studio_guide [topic]` returns `artstudio/agent_guide.md` (start, char3d, forge, motion,
  review, assets, rules). Prompts: `new_character_3d`, `forge_batch`, `rework_from_review`.
- If the MCP client starts it with a Python that lacks Pillow, it re-runs itself with `<repo>/.venv`.

## Pixel Forge redo + versions

`forge_redo project asset patch` rebuilds the same asset id from its recipe with the patch merged in
(`{"params":{...},"edits":{...}}`; `null` removes a key; `"replace": true` replaces; call-list assets take
`{"calls":[...]}`). Before the new frames move in, the old state is kept as a **full** version (`versions/vN` with
frames, source and base frames, patches, recipe; `versions[].recipe` records the old builder params / edits).
`asset_versions` lists them, `asset_restore` restores one (keeping the current state as another version first).
Sprite-editor pixel patches stay with the old version (`redo.dropped_pixel_patches`).

## Review inbox for generated assets ("accept" gate)

`submit_for_review project assets note` marks assets as waiting for a person; `review_queue` lists them next to the
3D gates (`kind: asset`, `gate: accept`). The person accepts or reworks with a note (UI, or CLI
`review decide --i-am-human`). A rework shows up as `status: rejected` with the note and `suggested_next: forge_redo`;
a redo puts the asset back in the inbox (`review.round + 1`). `wait_for_review` blocks until a decision (3D gate,
given assets, or anything waiting). The inbox UI itself is P4.

## Tools

System: `studio_guide`, `studio_open_ui`, `system_health`, `project_list`, `project_create`, `job_status`, `job_cancel`.
Assets: `source_list`, `source_templates`, `asset_search`, `asset_get`, `asset_preview`, `asset_tag`, `asset_link`,
`asset_fork`, `asset_versions`, `asset_restore`, `assets_migrate_links` (report only).
3D: `char3d_create`, `char3d_status`, `char3d_submit`, `char3d_run`, `char3d_rerun`, `char3d_set_profile`.
Remix + library: `remix_ops`, `remix_preview`, `remix_create`, `remix_ai`, `forge_variants`, `library_batch`, `library_collections`,
`trash_restore`. Flow: `flow_status`, `env_status`.
Pixel Forge: `forge_builders`, `forge_preview`, `forge_create`, `forge_redo`, `forge_draw`.
Motion Studio: `motion_create`, `motion_status`, `motion_plan`, `motion_prompts`, `motion_generate_action`,
`motion_rerun_action`. Review: `review_queue`, `review_get`, `submit_for_review`, `wait_for_review`.
