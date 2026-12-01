"""TEST DOUBLE for Blender — never art. Used via ARTSTUDIO_BLENDER="<python> tests/fake_blender.py".

It recognises the studio's Blender step scripts by name and writes the files the real scripts would write,
as flat synthetic shapes (a labelled capsule figure), so the pipeline orchestration, the owner's Python
post-processing tools and the review flow can be tested on a machine without Blender or a GPU.

  --version                      -> "Blender 5.3.0 (fake test double)"
  stylize_npr_pipeline (env)     -> <ART3D_ASSET_DIR>/outputs/<name>_npr_rigged.{blend,glb} + renders/*.png
  export_sprite_sequence (args)  -> <tmp>/<dir>/raw_{cel,depth,normal,albedo}_NN.png + <tmp>/sprite_meta.json
  studio_qa (args)               -> result json {"ok": true, "report": {"pass": true, "fake": true}}
FAKE_BLENDER_MODE=fail makes every script exit 3; FAKE_BLENDER_VERSION overrides the reported version.
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

DIRS = {"down": 0, "left": 1, "right": 2, "up": 3}


def figure(size, t, d):
    """Synthetic capsule body + head + staff; t in [0,1) moves it a little (fixture, not artwork)."""
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    s = size / 256
    dx = math.sin(t * 2 * math.pi) * 6 * s
    body = [96 * s + dx, 70 * s, 160 * s + dx, 232 * s]
    dr.rounded_rectangle(body, radius=int(20 * s), fill=(110, 60, 150, 255))
    dr.ellipse((104 * s + dx, 24 * s, 152 * s + dx, 76 * s), fill=(235, 200, 170, 255))
    sx = (60 if d in ("down", "left") else 190) * s + dx
    dr.line((sx, 40 * s, sx, 236 * s), fill=(200, 170, 60, 255), width=max(2, int(6 * s)))
    return im


def export_sprites(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--action")
    p.add_argument("--cycle-frames", type=int, default=60)
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--pixel-amp", type=float, default=2.8)
    p.add_argument("--weapon-style", default="staff")
    p.add_argument("--hd-size", type=int, default=256)
    p.add_argument("--pixel-size", type=int, default=64)
    p.add_argument("--directions", nargs="*")
    p.add_argument("--framing-from")
    p.add_argument("--out-dir", required=True)
    p.add_argument("--tmp-dir", required=True)
    a, _ = p.parse_known_args(argv)
    if a.framing_from and not os.path.isfile(a.framing_from):
        print("framing-from missing", file=sys.stderr)
        sys.exit(4)
    hd = a.hd_size
    for d in a.directions:
        t_dir = os.path.join(a.tmp_dir, d)
        os.makedirs(t_dir, exist_ok=True)
        for i in range(a.frames):
            cel = figure(hd, i / a.frames, d)
            cel.save(os.path.join(t_dir, f"raw_cel_{i:02d}.png"))
            al = np.asarray(cel)[..., 3] > 0
            depth = np.where(al, 30000, 65535).astype(np.uint16)
            Image.fromarray(depth).save(os.path.join(t_dir, f"raw_depth_{i:02d}.png"))
            nrm = np.zeros((hd, hd, 3), np.uint8)
            nrm[..., 0], nrm[..., 1], nrm[..., 2] = 128, 60, 200
            Image.fromarray(nrm, "RGB").save(os.path.join(t_dir, f"raw_normal_{i:02d}.png"))
            cel.save(os.path.join(t_dir, f"raw_albedo_{i:02d}.png"))
    meta = {"frames": a.frames, "hd_size": hd, "pixel_size": a.pixel_size, "ortho_scale": 1.3958, "z_lo": 2.2,
            "z_hi": 4.2, "directions": a.directions, "framing": {"fake": True}, "is_test_fixture": True}
    with open(os.path.join(a.tmp_dir, "sprite_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print("SPRITE_EXPORT_V2_DONE (fake)")


def stylize():
    asset = os.environ["ART3D_ASSET_DIR"]
    name = os.environ.get("ART3D_NAME", "chibi_mage")
    for raw in ("mage_body_raw.glb", "mage_staff_raw.glb"):
        if not os.path.isfile(os.path.join(asset, "raw", raw)):
            print(f"missing raw/{raw}", file=sys.stderr)
            sys.exit(5)
    out = os.path.join(asset, "outputs")
    ren = os.path.join(asset, "renders")
    os.makedirs(out, exist_ok=True)
    os.makedirs(ren, exist_ok=True)
    with open(os.path.join(out, f"{name}_npr_rigged.blend"), "w", encoding="utf-8") as f:
        f.write("FAKE BLEND - test fixture\n" + json.dumps({k: v for k, v in os.environ.items() if k.startswith("ART3D_")}))
    with open(os.path.join(out, f"{name}_npr_rigged.glb"), "wb") as f:
        f.write(b"glTF-fake-test-fixture")
    for key in ("contact_sheet_rest", "detail_check", "compare_local", "idle_strip"):
        row = Image.new("RGBA", (256 * 4, 256), (40, 40, 46, 255))
        for i, d in enumerate(DIRS):
            row.alpha_composite(figure(256, 0, d), (i * 256, 0))
        row.save(os.path.join(ren, f"{key}.png"))
    print("NPR_STYLE_OK (fake)")


def studio_qa(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--result", required=True)
    a, _ = p.parse_known_args(argv)
    with open(a.result, "w", encoding="utf-8") as f:
        json.dump({"ok": True, "report": {"pass": True, "fake": True}}, f)


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print(f"Blender {os.environ.get('FAKE_BLENDER_VERSION', '5.3.0')} (fake test double)")
        return
    script = os.path.basename(args[args.index("-P") + 1]) if "-P" in args else ""
    rest = args[args.index("--") + 1:] if "--" in args else []
    if os.environ.get("FAKE_BLENDER_MODE") == "fail":
        print(f"FAKE failure in {script}", file=sys.stderr)
        sys.exit(3)
    if script == "export_sprite_sequence.py":
        export_sprites(rest)
    elif script == "stylize_npr_pipeline.py":
        stylize()
    elif script == "studio_qa.py":
        studio_qa(rest)
    else:
        print(f"fake_blender: unknown script {script}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
