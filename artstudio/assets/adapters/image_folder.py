"""``image_folder``: the simplest generic source — every PNG/GIF under the folder is one item.

config: ``cell`` [w, h] (cut horizontal strips into cells; default: whole image = one frame), ``frame_ms`` (100),
``type`` (an asset type; default "other", "animation" when a file has several cells), ``tags`` (added to every item),
``group``, ``loop`` (bool), ``pivot`` ("bottom" | "center"), ``extensions`` (e.g. [".gif"]). Folder names become tags.
"""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image

NAME = "image_folder"
EXT = (".png", ".gif", ".webp")


def available(root: Path, config: dict) -> bool:
    return root.is_dir() and any(p.suffix.lower() in EXT for p in root.rglob("*") if p.is_file())


def _files(root: Path, config: dict | None = None) -> list[Path]:
    ext = tuple(x.lower() for x in (config or {}).get("extensions") or EXT)
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in ext and not p.name.startswith("."))


def _tag(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def items(root: Path, options: dict, config: dict) -> list[dict]:
    cell = config.get("cell")
    out = []
    seen = set()
    for f in _files(root, config):
        rel = f.relative_to(root).as_posix()
        with Image.open(f) as im:
            n = max(1, im.width // int(cell[0])) if cell else getattr(im, "n_frames", 1)
        tags = list(config.get("tags", [])) + [_tag(p) for p in Path(rel).parent.parts] + [_tag(f.stem)]
        iid = rel.rsplit(".", 1)[0].lower()
        iid = rel.lower() if iid in seen else iid
        seen.add(iid)
        out.append({"id": iid, "name": f.stem.replace("_", " "), "file": rel, "frames": n,
                    "type": config.get("type") or ("animation" if n > 1 else "other"), "group": config.get("group", "Sprites"),
                    "tags": [t for t in tags if t]})
    return out


def load(item: dict, root: Path, options: dict, config: dict) -> dict:
    path = root / item["file"]
    ms = int(config.get("frame_ms", 100))
    with Image.open(path) as im:
        if getattr(im, "n_frames", 1) > 1 and not config.get("cell"):
            frames = []
            for i in range(im.n_frames):
                im.seek(i)
                frames.append((im.convert("RGBA"), int(im.info.get("duration") or ms)))
        else:
            sheet = im.convert("RGBA")
            if config.get("cell"):
                cw, ch = int(config["cell"][0]), int(config["cell"][1])
                frames = [(sheet.crop((i * cw, 0, (i + 1) * cw, ch)), ms) for i in range(max(1, sheet.width // cw))]
            else:
                frames = [(sheet, ms)]
    w, h = frames[0][0].size
    piv = [w // 2, h // 2] if config.get("pivot") == "center" else [w // 2, h - 1]
    return {"frames": frames, "canvas": [w, h], "pivot": piv, "loop": bool(config.get("loop", len(frames) > 1)),
            "source_file": path}
