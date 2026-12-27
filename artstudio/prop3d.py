"""Prop turner: one picture → 3D mesh (TripoSR) → sprites from every side. For items and props, not characters.

The mesh is kept with the asset (``source/mesh.obj``), so other angles or sizes need no new 3D run.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

from .animation import create_animation_asset
from .easy import cut_out
from .processing.frames import apply_palette, median_cut_palette
from .providers.base import JobContext
from .qa import check_asset
from .util import StudioError, new_id, now, sha256_file

DIRS8 = ["south", "south_east", "east", "north_east", "north", "north_west", "west", "south_west"]


class Prop3DMixin:
    def _prop_image(self, pid: str, asset: str | None, image: str | None, out: Path) -> Path:
        if asset:
            c = self.remix_clip(pid, asset)
            im = Image.fromarray(c.frames[0], "RGBA")
            k = max(1, 512 // max(im.size))
            im = im.resize((im.width * k, im.height * k), Image.NEAREST)
        elif image:
            with Image.open(image) as f:
                im = f.convert("RGBA")
        else:
            raise StudioError("Choose an asset or a picture", code="bad_request")
        if im.getchannel("A").getextrema()[0] == 255:
            im, state = cut_out(im)
            if state == "failed":
                raise StudioError("The background is too busy to remove. Use a picture with one object on a plain background.", code="busy_background")
        if not im.getchannel("A").getbbox():
            raise StudioError("The picture is empty after removing the background", code="bad_request")
        p = out / "input.png"
        im.save(p)
        return p

    def prop3d(self, pid: str, *, asset: str | None = None, image: str | None = None, mesh_from: str | None = None, name: str | None = None, views: int = 8,
               size: int = 64, pitch: float = 25, start: float = 0, colors: int = 32, resolution: int = 192, split: bool = False, ctx=None) -> dict:
        """mesh_from: an earlier prop asset whose stored mesh is rendered again (no 3D run)."""
        from . import mesh3d
        ctx = ctx or JobContext()
        views, size = max(1, min(32, int(views))), max(16, min(512, int(size)))
        if split and views not in (4, 8):
            raise StudioError("Separate direction assets need 4 or 8 views", code="bad_request")
        out = self.ws.root / "tmp" / new_id("p3d")
        out.mkdir(parents=True, exist_ok=True)
        try:
            meta: dict = {}
            fixture = False
            if mesh_from:
                src = self.ws.get_asset(pid, mesh_from)
                mesh = self.ws.asset_dir(pid, mesh_from) / "source" / "mesh.obj"
                if not mesh.is_file():
                    raise StudioError("This asset has no stored mesh", code="bad_mesh")
                base, fixture = src["name"], bool(src["provider"].get("is_test_fixture"))
            else:
                inp = self._prop_image(pid, asset, image, out)
                mesh = out / "mesh.obj"
                meta = self.envs.run_triposr(inp, mesh, ctx, resolution)
                fixture = bool(meta.get("is_test_fixture"))
                base = self.ws.get_asset(pid, asset)["name"] if asset else "Prop"
            ctx.progress(0.88, "drawing the views")
            frames = mesh3d.views(mesh, views, size, float(pitch), float(start))
            if colors:
                pal = median_cut_palette(frames, int(colors))
                frames = [apply_palette(f, pal) for f in frames]
            piv = [size // 2, max(f.getchannel("A").getbbox()[3] for f in frames if f.getchannel("A").getbbox()) - 1]
            prov = {"id": "triposr", "kind": "image_to_3d", "is_test_fixture": fixture, "details": {**meta, "views": views, "pitch": pitch}}
            sets = [(f"{name or base} — {DIRS8[i * 8 // views].replace('_', '-')}", DIRS8[i * 8 // views], [f]) for i, f in enumerate(frames)] if split else [
                (name or f"{base} — 360°", "none", frames)]
            made = []
            for nm, d, fr in sets:
                a = create_animation_asset(self.ws, pid, nm[:120], [(f, 120) for f in fr], anim_name="turn" if not split else "idle", direction=d, mode="pixel",
                                           params={"mode": "pixel", "anchor": "source", "padding": 0, "canvas": [size, size], "pivot": piv, "source_pivot": piv},
                                           provider=prov, origin="fixture" if fixture else "generated", asset_type="item", loop=True,
                                           tags=["prop", "3d", "turntable"] + (["test-fixture"] if fixture else []))
                dst = self.ws.asset_dir(pid, a["id"]) / "source" / "mesh.obj"
                shutil.copyfile(mesh, dst)
                a["source_files"].append({"path": "source/mesh.obj", "role": "mesh", "origin": "generated", "sha256": sha256_file(dst)})
                a["prop3d"] = {"views": views, "pitch": pitch, "start": start, "size": size, "colors": colors, "resolution": resolution}
                if asset or mesh_from:
                    a["derived_from"] = {"asset_id": asset or mesh_from, "at": now()}
                self.ws.save_asset(a)
                check_asset(self.ws, a)
                made.append(a["id"])
            return {"asset_ids": made, "asset_id": made[0], **meta}
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def _job_prop3d(self, p, ctx, budget, job):
        return self.prop3d(job["project_id"], ctx=ctx, **p)
