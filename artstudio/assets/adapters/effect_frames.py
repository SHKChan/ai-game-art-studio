"""``effect_frames``: effect packs described by a ``pack.json`` + per-effect grid manifests (exact cell rects,
per-frame durations, pivot) — the PVFX Foundry layout. ``lit`` tier keeps soft alpha. config:

  magic [categories that are spells], category_tags {category: tags}, drop_tags, synonyms {tag: extra tags}, pack_tag.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

NAME = "effect_frames"


def available(root: Path, config: dict) -> bool:
    return (root / "pack.json").is_file() and (root / "effects").is_dir()


def _tags(e: dict, config: dict) -> list[str]:
    cat = e["category"]
    drop = set(config.get("drop_tags", []))
    tags = [t for t in e.get("tags", []) if t not in drop] + [cat] + config.get("category_tags", {}).get(cat, [])
    if cat in config.get("magic", []):
        tags += ["skill", "spell", "magic"]
    for t in list(tags):
        tags += config.get("synonyms", {}).get(t, [])
    tags += ["effect", "vfx", config.get("pack_tag", ""), "pixel-art"] + (["loop"] if e.get("loop") else ["one-shot"])
    return [t for t in tags if t]


def items(root: Path, options: dict, config: dict) -> list[dict]:
    pack = json.loads((root / "pack.json").read_text(encoding="utf-8"))
    tier = options.get("tier", "lit")
    magic = set(config.get("magic", []))
    out = []
    for e in pack["effects"]:
        cat = e["category"]
        group = "UI" if cat == "ui" else ("Scenery" if cat == "ambient" else ("Spells" if cat in magic else "Effects"))
        typ = "ui" if cat == "ui" else "effect"
        tiers = [tier] + [t for t in ("lit", "strict") if t != tier]
        art = next((e["artifacts"][t]["grid"] for t in tiers if (root / e["artifacts"][t]["grid"]["manifest"]).is_file()), None)
        if art is None:
            continue
        base = {"type": typ, "group": group, "frames": e["frames"], "description": e.get("description", ""),
                "loop": bool(e.get("loop")), "size": e.get("size")}
        out.append({**base, "id": e["id"], "name": e["name"], "tags": _tags(e, config), "manifest": art["manifest"]})
        if options.get("variants"):
            for vname, v in (e.get("variants") or {}).items():
                va = next((v["artifacts"][t]["grid"] for t in tiers if (root / v["artifacts"][t]["grid"]["manifest"]).is_file()), None)
                if va:
                    out.append({**base, "id": f"{e['id']}@{vname}", "name": f"{e['name']} ({vname})",
                                "tags": _tags(e, config) + [vname, "colour-variant"], "manifest": va["manifest"]})
    return out


def load(item: dict, root: Path, options: dict, config: dict) -> dict:
    mpath = root / item["manifest"]
    man = json.loads(mpath.read_text(encoding="utf-8"))
    sheet_path = mpath.parent / man["frames"][0]["sheet"]["image"]
    with Image.open(sheet_path) as im:
        sheet = im.convert("RGBA")
    w, h = man["source_size"]
    frames, rects = [], []
    for f in man["frames"]:
        s = f["sheet"]
        d = f["duration"]
        r = [s["x"], s["y"], s["width"], s["height"]]
        frames.append((sheet.crop((r[0], r[1], r[0] + r[2], r[1] + r[3])), max(1, round(d["numerator_ms"] / d.get("denominator", 1)))))
        rects.append(r)
    piv = list(man.get("pivot") or [w // 2, h - 1])
    clamped = [min(max(piv[0], 0), w - 1), min(max(piv[1], 0), h - 1)]   # a few effects pivot just outside their cell
    return {"frames": frames, "canvas": [w, h], "pivot": clamped,
            "loop": man.get("loop_mode", "none") != "none" or item.get("loop", False), "source_file": sheet_path,
            "source_rects": rects, "binary_alpha": man.get("tier") == "strict",
            "extra": {"vfx": {"pack": item.get("source", ""), "effect": item["id"], "tier": man.get("tier"), "pivot": piv,
                              "description": item.get("description", "")}}}
