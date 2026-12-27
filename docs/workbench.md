# Remix, library, AI flow and local environments (v0.10)

[中文](workbench.zh-CN.md)

## Environments (System & settings → Environments)

One click installs **ComfyUI** (~12 GB plus models) or **TripoSR** (~10 GB incl. its model). Code: `artstudio/envs/`.

1. disk check, `uv` (private copy under `<root>/tools`) 2. source archive from GitHub (newest ComfyUI release) 3. private
Python (`<root>/<name>/.venv`; uv fetches a fitting Python when none is installed) 4. PyTorch for this GPU
(`--torch-backend auto`) + requirements 5. TripoSR: weights from Hugging Face 6. one test start, then the studio connects.

- Every step is skipped when done: installing again continues. Logs: `<workspace>/logs/install-*.log`, also on the page.
- Default root: `%LOCALAPPDATA%\ArtStudioEnvs` / `~/.local/share/ai-game-art-studio/envs`; setting `envs.root`.
- TripoSR's `torchmcubes` needs a CUDA + C++ build; `envs/triposr_shim/` replaces it with scikit-image, and `rembg` with
  the studio's own background removal. `envs/triposr_run.py` runs in TripoSR's Python.
- An existing ComfyUI (also the portable build) can be adopted. Only a ComfyUI the studio started can be stopped by it.
- Model downloads: `.safetensors` / `.sft` / `.gguf`, resumable; pickle formats need an explicit yes.
- Mirrors: `envs.pip_index`, `envs.hf_endpoint`, `envs.github_proxy`.

## Connections (System & settings → Connections)

`openai_image`, `gemini_image`, `a1111`, `comfyui` (another server), `http_json` (your own endpoint: JSON body with
`{{prompt}} {{negative}} {{seed}} {{width}} {{height}} {{model}} {{strength}} {{image}} {{image_url}}`, result path,
optional polling) and `openai_chat` (writes action prompts). Code: `connections.py`, `providers/custom.py`.

- Records live in `studio.config.json` → `connections`; keys in the user profile (`secrets.py`, plain text, owner-readable;
  override with `ARTSTUDIO_SECRETS`) or in an environment variable (`key_env`). Keys never reach the browser, agents,
  jobs, backups or a new server address.
- "Test" lists models only; nothing is generated.

## AI flow

- **Overview**: a generator per stage (`routes`: prompts, reference, actions, frames, remix), processing defaults, "wait
  for my go" (`hold`: off / agent / all), daily limits, usage. `provider=auto` in ops and the API follows the route.
- **Queue & runs**: pause, next, cancel, retry, edit before start, run again with changes; every call keeps the prompt and
  parameters really sent and the raw picture (`<workspace>/flow/traces`).
- **Profiles & rules**: named generator + workflow + parameters; text added to every prompt, global and per project.
- State: `<workspace>/flow/flow.json`, ledger `usage-YYYY-MM.jsonl`. All generator calls go through `FlowControl.call`.

## Remix

A chain of steps on one or many assets (`artstudio/remix.py`: `OPS`, `PRESETS`), saved as a new asset (`derived_from`,
`remix.chain`) or in place with the old state kept as a version. AI redraw puts up to 16 frames in one sheet on a flat
backdrop, redraws it and cuts it back to the same place, size and timing. 3D turnaround (`prop3d.py`, `mesh3d.py`):
picture → TripoSR mesh → directional sprites; the mesh stays with the asset. Pixel Forge "Ideas" draws random valid variants.

CLI: `artstudio remix ops|preview|create|ai`, `forge variants`, `assets batch|collections|untrash`, `studio flow|envs`.

## Library

Groups, collections (drag assets in), saved searches, details with origin and derived assets, multi-select batch bar,
undo for deletes, trash, duplicates, disk use. Keys: `/`, arrows, Enter, F, R, Delete, Ctrl+A. State:
`projects/<pid>/library.json`. Dropping files on any page imports them.
