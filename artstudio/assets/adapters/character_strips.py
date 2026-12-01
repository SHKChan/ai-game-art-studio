"""``character_strips``: one folder per character, one horizontal strip per action (``<Char>_<Action>.png``),
fixed square cells, side view. Shape of Zerie's Tiny RPG packs; names/tags come from the descriptor ``config``:

  cell, frame_ms, pack_tag, extra_tags, characters {folder: {name, tags, description}}, action_tags {action: tags},
  special_tags {"Folder/action": tags}, looping [actions], action_pattern (regex with ``char`` and ``act``),
  projectile (optional file inside each character folder).
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

NAME = "character_strips"


def _char_dir(root: Path, folder: str, shadows: bool) -> Path | None:
    base = root / folder
    for d in ([base / f"{folder} with shadows"] if shadows else []) + [base / folder, base]:
        if d.is_dir() and any(d.glob(f"{folder}_*.png")):
            return d
    return None


def available(root: Path, config: dict) -> bool:
    return root.is_dir() and any(_char_dir(root, f, False) for f in config.get("characters", {}))


def char_slug(folder: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", folder.lower()).strip("-")


def items(root: Path, options: dict, config: dict) -> list[dict]:
    cell = int(config.get("cell", 100))
    pat = re.compile(config.get("action_pattern", r"^(?P<char>.+)_(?P<act>[A-Za-z]+\d*)\.png$"))
    out = []
    for folder, info in config.get("characters", {}).items():
        d = _char_dir(root, folder, options.get("shadows", True))
        if not d:
            continue
        for f in sorted(d.glob("*.png")):
            m = pat.match(f.name)
            if not m or m["char"] != folder:
                continue              # skip combined overview sheets
            act = m["act"].lower()
            with Image.open(f) as im:
                n = im.width // cell
            group = "Characters" if "hero" in info.get("tags", []) else "Monsters"
            tags = info.get("tags", []) + config.get("action_tags", {}).get(act, []) + \
                config.get("special_tags", {}).get(f"{folder}/{act}", []) + ["action:" + act] + \
                [config.get("pack_tag", "")] + config.get("extra_tags", []) + (["shadow"] if "with shadows" in d.name else [])
            out.append({"id": f"{char_slug(folder)}/{act}", "name": f"{info['name']} · {m['act']}", "type": "animation",
                        "group": group, "tags": [t for t in tags if t], "frames": n, "action": act, "direction": "right",
                        "character": {"key": char_slug(folder), "name": info["name"],
                                      "description": info.get("description", ""), "tags": info.get("tags", [])},
                        "file": str(f.relative_to(root).as_posix())})
        proj = config.get("projectile")
        if proj and (root / folder / proj).is_file():
            out.append({"id": f"{char_slug(folder)}/arrow", "name": f"{info['name']} · Arrow", "type": "effect",
                        "group": "Effects", "frames": 1, "file": str((root / folder / proj).relative_to(root).as_posix()),
                        "tags": ["projectile", "arrow", "bow", "ranged", "effect", "side-view", config.get("pack_tag", "")]})
    return out


def _feet(root: Path, item: dict, config: dict) -> list[int]:
    """Pivot = bottom centre of the character in its first idle frame (no shadow), same for every action."""
    from ...processing.frames import alpha_bbox
    cell = int(config.get("cell", 100))
    folder = next((f for f in config["characters"] if char_slug(f) == item["character"]["key"]), None)
    d = _char_dir(root, folder, False) if folder else None
    src = d / f"{folder}_Idle.png" if d else None
    if not src or not src.is_file():
        return [cell // 2, cell - 1]
    with Image.open(src) as im:
        b = alpha_bbox(im.convert("RGBA").crop((0, 0, cell, cell)), 128)
    return [round((b[0] + b[2]) / 2), b[3]] if b else [cell // 2, cell - 1]


def load(item: dict, root: Path, options: dict, config: dict) -> dict:
    cell, ms = int(config.get("cell", 100)), int(config.get("frame_ms", 100))
    path = root / item["file"]
    with Image.open(path) as im:
        sheet = im.convert("RGBA")
    if item["type"] == "effect":
        return {"frames": [(sheet, ms)], "canvas": list(sheet.size), "pivot": [sheet.width // 2, sheet.height // 2],
                "loop": False, "source_file": path}
    n = sheet.width // cell
    frames = [(sheet.crop((i * cell, 0, (i + 1) * cell, cell)), ms) for i in range(n)]
    act = item["action"]
    return {"frames": frames, "canvas": [cell, cell], "pivot": _feet(root, item, config),
            "loop": act in config.get("looping", []), "hold_last": act == "death", "source_file": path, "anim_name": act,
            "direction": "right", "source_rects": [[i * cell, 0, cell, cell] for i in range(n)]}
