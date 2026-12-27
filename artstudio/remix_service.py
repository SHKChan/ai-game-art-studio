"""Remix jobs of the studio: preview a chain, save the result (new asset or new version), variants, batches, AI redraw,
user presets. The picture work itself is in ``artstudio.remix``."""
from __future__ import annotations

import base64
import copy
import io
import shutil
from pathlib import Path

from PIL import Image

from . import remix
from .animation import create_animation_asset, load_frames
from .providers.base import GenerationError, GenerationRequest, JobContext
from .qa import check_asset
from .util import StudioError, new_id, now, read_json, slug, write_json


def png_url(im: Image.Image) -> str:
    b = io.BytesIO()
    im.save(b, "PNG")
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


class RemixMixin:
    """Mixed into Studio (needs ws, registry, flow, jobs)."""

    # ---------- clips
    def remix_clip(self, pid: str, aid: str) -> remix.Clip:
        a = self.ws.get_asset(pid, aid)
        if not a.get("animation"):
            raise StudioError(f"{a['name']} has no picture yet", code="bad_remix")
        fr = load_frames(self.ws, a)
        if not fr:
            raise StudioError(f"{a['name']} has no frames", code="bad_remix")
        an = a["animation"]
        return remix.from_images([im for _, im in fr], [f["duration_ms"] for f, _ in fr], an["pivot"], an["loop"]["enabled"], a["art_style"] == "pixel")

    def _remix_run(self, pid: str, aid: str, chain: list, clip: remix.Clip | None = None):
        chain = remix.normalize_chain(chain)
        ctx = remix.Context(lambda x: self.remix_clip(pid, x))
        c = remix.apply_chain(clip or self.remix_clip(pid, aid), chain, ctx)
        if not any((f[..., 3] > 0).any() for f in c.frames):
            raise StudioError("Nothing is visible any more after these steps", code="bad_remix")
        return c, chain, ctx

    def remix_preview(self, pid: str, aid: str, chain: list) -> dict:
        src = self.remix_clip(pid, aid)
        pal = remix.palette_of(src)
        c, chain, ctx = self._remix_run(pid, aid, chain, src)
        return {"frames": [png_url(im) for im in remix.to_images(c)], "durations": c.durations, "size": list(c.size), "pivot": list(c.pivot), "loop": c.loop,
                "source_palette": pal, "palette": remix.palette_of(c), "notes": sorted(set(c.notes)), "chain": chain}

    def remix_variants(self, pid: str, aid: str, presets: list[str] | None = None) -> dict:
        """One small picture per preset, to pick from."""
        base = self.remix_clip(pid, aid)
        out = []
        for p in self.remix_presets():
            if presets and p["id"] not in presets:
                continue
            try:
                c, _, _ = self._remix_run(pid, aid, p["chain"], copy.deepcopy(base))
            except StudioError as e:
                out.append({"id": p["id"], "error": str(e)})
                continue
            im = remix.to_images(c)[len(c.frames) // (2 if len(base.frames) > 1 else 4)]
            if max(im.size) > 160:
                im.thumbnail((160, 160), Image.NEAREST if c.pixel else Image.LANCZOS)
            out.append({"id": p["id"], "thumb": png_url(im), "frames": len(c.frames)})
        return {"variants": out}

    # ---------- saving
    def remix_save(self, pid: str, aid: str, chain: list, name: str | None = None, replace: bool = False, ctx=None,
                   ai: dict | None = None, clip: remix.Clip | None = None, provider: dict | None = None) -> dict:
        """Save the remixed picture as a new asset, or (replace) as the same asset with the old state kept as a version."""
        src = self.ws.get_asset(pid, aid)
        if replace:
            self.ws.require_owned(src)
        c, chain, rc = self._remix_run(pid, aid, chain, clip)
        frames = list(zip(remix.to_images(c), c.durations))
        piv = [int(v) for v in c.pivot]
        an = src["animation"]
        w, h = c.size
        steps = [s["op"] for s in chain if not s.get("off")]
        fixture = bool((src.get("provider") or {}).get("is_test_fixture") or (provider or {}).get("is_test_fixture"))
        partial = any(((f[..., 3] > 0) & (f[..., 3] < 255)).any() for f in c.frames)
        params = {"mode": "pixel" if c.pixel else "hd", "anchor": "source", "padding": 0, "canvas": [w, h], "pivot": piv, "source_pivot": piv,
                  **({"binary_alpha": False} if c.pixel and partial else {})}
        new = create_animation_asset(
            self.ws, pid, (name or f"{src['name']} — {steps[-1] if steps else 'remix'}")[:120], frames, anim_name=an["name"], direction=an["direction"],
            mode=params["mode"], params=params, provider=provider or {"id": "remix", "kind": "derived", "is_test_fixture": fixture},
            character_id=src.get("character_id"), origin="generated" if ai and not fixture else "fixture" if fixture else "edited", asset_type=src["type"],
            loop=c.loop, events=[e for e in an.get("events", []) if e["frame"] < len(frames)] if len(frames) == len(an["frames"]) else [],
            tags=[t for t in src.get("tags", []) if t not in ("procedural", "pack")] + ["remix"] + (["test-fixture"] if fixture else []))
        link = src.get("link") or {}
        inherited = src.get("derived_from") or {}
        new["derived_from"] = {"asset_id": aid, "at": now(), "others": rc.used,
                               **{k: link.get(k) or inherited.get(k) for k in ("source_id", "item_id") if link.get(k) or inherited.get(k)}}
        new["remix"] = {"chain": chain, "source": aid, **({"ai": ai} if ai else {})}
        an2 = new["animation"]
        if any(f[0, :, 3].any() or f[-1, :, 3].any() or f[:, 0, 3].any() or f[:, -1, 3].any() for f in c.frames):
            an2["full_bleed"] = True        # placed 1:1 on purpose, e.g. tiles and trimmed icons
        self.ws.save_asset(new)
        check_asset(self.ws, new)
        if replace:
            out = self._adopt_redo(src, self.ws.get_asset(pid, new["id"]), {"builder": None, "params": {}, "edits": {}},
                                   {"remix": chain}, name, "remix: " + ", ".join(steps[:6]))
            shutil.rmtree(self.ws.asset_dir(pid, new["id"]), ignore_errors=True)
            return out
        return self.ws.get_asset(pid, new["id"])

    def remix_batch(self, pid: str, aids: list[str], chains: list[dict], replace: bool = False, suffix: str = "", ctx=None) -> dict:
        """Every asset × every chain ({"name", "chain"}). One failing pair does not stop the others."""
        ctx = ctx or JobContext()
        if replace and len(chains) > 1:
            raise StudioError("Replacing works with one look at a time", code="bad_remix")
        done, failed, n = [], {}, max(1, len(aids) * len(chains))
        for i, (aid, ch) in enumerate((a, c) for a in aids for c in chains):
            ctx.check_cancel()
            try:
                src = self.ws.get_asset(pid, aid)
                label = ch.get("name") or suffix
                ctx.progress(i / n, f"{src['name']} · {label or 'remix'} ({i + 1}/{n})")
                done.append(self.remix_save(pid, aid, ch["chain"], None if replace or not label else f"{src['name']} — {label}", replace)["id"])
            except (StudioError, OSError) as e:
                failed[f"{aid} · {ch.get('name') or ''}".strip(" ·")] = str(e)
        if failed and not done:
            raise StudioError("; ".join(f"{k}: {v}" for k, v in list(failed.items())[:4]), code="bad_remix")
        return {"asset_ids": done, "asset_id": done[-1] if done else None, "failed": failed}

    # ---------- AI redraw
    def remix_ai(self, pid: str, aid: str, prompt: str, provider_id: str = "auto", workflow_id: str | None = None, params: dict | None = None,
                 strength: float = 0.5, chain: list | None = None, name: str | None = None, keep_palette: bool = False, ctx=None, budget=None) -> dict:
        """Redraw an asset with a generator, following an instruction. All frames go in one sheet with a fixed grid, so
        they stay consistent and come back to exactly the same place, size and timing."""
        ctx = ctx or JobContext()
        if not str(prompt or "").strip():
            raise StudioError("Write what should change", code="no_description")
        chain = remix.normalize_chain(chain or [])
        src = self.ws.get_asset(pid, aid)
        clip = self.remix_clip(pid, aid)
        n = len(clip.frames)
        if n > 16:
            raise StudioError(f"AI redraw takes up to 16 frames; this animation has {n}. Use the “Choose frames” step on a copy first.", code="bad_remix")
        prov, provider_id, workflow_id, params = self._generator("remix", provider_id, workflow_id, params)
        from .processing.sheet import grid_for
        cols, rows = grid_for(n)
        w, h = clip.size
        gap = max(2, round(max(w, h) * 0.06))
        cw, ch = w + 2 * gap, h + 2 * gap
        px = max(256, min(2048, int(params.pop("work_size", None) or 1024)))      # SD 1.5 models like 512-768, newer ones 1024
        k = max(1, min(16, px // max(cw * cols, ch * rows))) if clip.pixel else max(0.25, min(4, px / max(cw * cols, ch * rows)))
        key = self._free_backdrop(clip)
        sheet = Image.new("RGBA", (cw * cols, ch * rows), (*key, 255))
        for i, im in enumerate(remix.to_images(clip)):
            sheet.alpha_composite(im, (i % cols * cw + gap, i // cols * ch + gap))
        big = sheet.resize((round(sheet.width * k), round(sheet.height * k)), Image.NEAREST if clip.pixel else Image.LANCZOS)
        out = self.ws.root / "tmp" / new_id("rmx")
        out.mkdir(parents=True, exist_ok=True)
        ref = out / "sheet.png"
        big.convert("RGB").save(ref)
        zh = str(self.prompt_language(pid)).startswith("zh")
        hexkey = "#%02x%02x%02x" % key
        what = (f"这是一张 {cols} 列 × {rows} 行的游戏动画表，共 {n} 帧" if n > 1 else "这是一张游戏素材图") if zh else (
            f"This is a game sprite sheet: {cols} columns x {rows} rows, {n} frames" if n > 1 else "This is one game sprite")
        text = (f"{what}，纯色背景 {hexkey}。请按以下要求重绘：{prompt.strip()}。每一帧的位置、大小、姿势和轮廓保持不变，各帧保持一致，背景保持同样的纯色，"
                f"不要添加文字、边框或格线。画风：{'清晰硬边像素画' if clip.pixel else '高清 2D 游戏素材'}。" if zh else
                f"{what}, on a flat {hexkey} background. Redraw it as follows: {prompt.strip()}. Keep position, size, pose and outline of every frame, keep the "
                f"frames consistent with each other, keep the same flat background, add no text, borders or grid lines. "
                f"Style: {'crisp pixel art with hard edges' if clip.pixel else 'clean 2D game art'}.")
        params.setdefault("denoise", max(0.05, min(1.0, float(strength))))
        refs = [ref]
        if prov.family == "comfyui":
            workflow_id = workflow_id or "sd-image-to-image"
            params["reference_image"], refs = str(ref), []
        try:
            if budget is not None and prov.counts_toward_budget:
                budget.spend(1)
            res = self.flow.call(prov, GenerationRequest("remix", params, text, "text, watermark, grid lines, frame borders", refs, params.get("seed"), workflow_id, out), ctx,
                                 pid, "remix")
            fixture = bool(res.is_test_fixture or res.metadata.get("is_test_fixture"))
            with Image.open(res.images[0]) as im:
                got = im.convert("RGBA")
            ratio = (got.width / got.height) / (big.width / big.height)
            if not 0.8 < ratio < 1.25 and not fixture:
                raise GenerationError(f"The generator changed the shape of the sheet ({got.width}×{got.height}), so the frames cannot be cut out safely. "
                                      "Try again, or use a generator that keeps the size.", "bad_response")
            frames, empty = self._cut_ai(got, clip, cols, cw, ch, gap, rows)
            if len(empty) == n:
                raise GenerationError("The generator returned an empty picture", "no_outputs")
            if keep_palette and clip.pixel:
                from .processing.frames import apply_palette
                pal = remix.palette_of(clip, 64)
                frames = [apply_palette(f, pal) for f in frames]
            clip2 = remix.from_images(frames, clip.durations, clip.pivot, clip.loop, clip.pixel)
            pm = {"id": provider_id, "kind": prov.kind, "is_test_fixture": fixture, "details": {k: v for k, v in res.metadata.items() if k != "events"}}
            a = self.remix_save(pid, aid, chain, name or f"{src['name']} — {prompt.strip()[:40]}", clip=clip2, provider=pm,
                                ai={"prompt": prompt.strip()[:2000], "provider": provider_id, "workflow_id": workflow_id, "strength": params["denoise"], "empty_frames": empty})
            a["prompt"] = {"positive": text, "negative": "", "template": "remix"}
            if empty:
                a["tags"] = list(a["tags"]) + ["needs-review"]
            return self.ws.save_asset(a)
        finally:
            shutil.rmtree(out, ignore_errors=True)

    @staticmethod
    def _free_backdrop(clip: remix.Clip) -> tuple[int, int, int]:
        """A flat colour far from every colour of the sprite, so the background can be removed cleanly afterwards."""
        import numpy as np
        px = np.concatenate([f[f[..., 3] > 0][:, :3] for f in clip.frames]).astype(int)
        px = px[:: max(1, len(px) // 20000)]
        best = max(((0, 200, 80), (230, 0, 200), (0, 120, 255), (255, 255, 255), (128, 128, 128)), key=lambda c: np.abs(px - np.array(c)).sum(1).min())
        return best

    @staticmethod
    def _cut_ai(got: Image.Image, clip: remix.Clip, cols: int, cw: int, ch: int, gap: int, rows: int):
        """Back from the returned sheet to frames of the original size: one sampling grid for the whole sheet."""
        import numpy as np

        from .processing.frames import remove_background
        w, h = clip.size
        if got.getchannel("A").getextrema()[0] == 255:
            try:
                got = remove_background(got, mode="hd", method="auto", tolerance=48)[0]
            except StudioError:         # the generator painted a scene behind it: cut along the original outline instead
                got = None if got is None else got
        W, H = cw * cols, ch * rows
        if clip.pixel:
            # each target pixel = the most opaque-weighted average of the middle of its block (edges of blocks are blurry)
            s = 6
            a = np.asarray(got.convert("RGBa").resize((W * s, H * s), Image.BILINEAR if got.width < W * s else Image.BOX).convert("RGBA")).astype(np.float32)
            q = a.reshape(H, s, W, s, 4)[:, 1:s - 1, :, 1:s - 1]
            al = q[..., 3:4]
            col = (q[..., :3] * al).sum((1, 3)) / np.maximum(1, al.sum((1, 3)))
            on = al.mean((1, 3))[..., 0] >= 128
            arr = np.concatenate([np.rint(col), np.where(on, 255, 0)[..., None]], -1).astype(np.uint8)
            arr[~on] = 0
            small = Image.fromarray(arr, "RGBA")
        else:
            small = got.convert("RGBa").resize((W, H), Image.LANCZOS).convert("RGBA")
        frames, empty = [], []
        for i in range(len(clip.frames)):
            x, y = i % cols * cw + gap, i // cols * ch + gap
            f = small.crop((x, y, x + w, y + h))
            if np.asarray(f)[..., 3].mean() > 250 and clip.frames[i][..., 3].mean() < 200:   # background could not be removed
                f = Image.fromarray(np.where((clip.frames[i][..., 3:4] > 0), np.asarray(f), 0).astype(np.uint8), "RGBA")
            if not f.getchannel("A").getbbox():
                empty.append(i + 1)
            frames.append(f)
        return frames, empty

    # ---------- user presets
    def _preset_file(self) -> Path:
        return self.ws.root / "flow" / "remix_presets.json"

    def remix_presets(self) -> list[dict]:
        f = self._preset_file()
        mine = read_json(f) if f.is_file() else []
        return [*remix.PRESETS, *[dict(p, group="mine", mine=True) for p in mine]]

    def save_remix_preset(self, name: str, chain: list) -> dict:
        name = str(name or "").strip()[:60]
        if not name:
            raise StudioError("Give the look a name", code="bad_setting")
        chain = remix.normalize_chain(chain)
        if not chain:
            raise StudioError("Add at least one step first", code="bad_remix")
        f = self._preset_file()
        mine = [p for p in (read_json(f) if f.is_file() else []) if p["name"] != name]
        p = {"id": "my-" + (slug(name)[:24].strip("-") or "look") + "-" + new_id()[:4], "name": name, "name_zh": name, "chain": chain, "created_at": now()}
        write_json(f, [*mine, p])
        return dict(p, group="mine", mine=True)

    def delete_remix_preset(self, preset_id: str) -> dict:
        f = self._preset_file()
        mine = read_json(f) if f.is_file() else []
        write_json(f, [p for p in mine if p["id"] != preset_id])
        return {"deleted": preset_id}

    # ---------- jobs
    def _job_remix(self, p, ctx, budget, job):
        return self.remix_batch(job["project_id"], p["asset_ids"], p["chains"], bool(p.get("replace")), ctx=ctx)

    def _job_remix_ai(self, p, ctx, budget, job):
        done, failed = [], {}
        ids = p["asset_ids"]
        for i, aid in enumerate(ids):
            ctx.check_cancel()
            try:
                done.append(self.remix_ai(job["project_id"], aid, p["prompt"], p.get("provider_id") or "auto", p.get("workflow_id"), p.get("params"),
                                          p.get("strength", 0.5), p.get("chain"), p.get("name") if len(ids) == 1 else None, bool(p.get("keep_palette")),
                                          ctx, budget)["id"])
            except (GenerationError, StudioError) as e:
                if len(ids) == 1 or getattr(e, "code", "") in ("daily_limit", "provider_unavailable") or type(e).__name__ == "BudgetExceeded":
                    raise
                failed[aid] = str(e)
        if not done:
            raise GenerationError("; ".join(failed.values())[:800], "execution_error")
        return {"asset_ids": done, "asset_id": done[-1], "failed": failed}

    # ---------- Pixel Forge: surprise me
    def forge_variants(self, builder: str, params: dict | None = None, count: int = 8, seed: int | None = None, keep: list[str] | None = None) -> dict:
        """Random but valid settings around a builder: enum choices, sizes of numbers, a colour turn. `keep` = params to leave."""
        import random

        from .procedural import BUILDERS
        b = BUILDERS.get(builder)
        if not b:
            raise StudioError(f"Unknown builder {builder}. Available: {sorted(BUILDERS)}")
        seed = int(seed) if seed is not None else random.randrange(1, 10**6)
        rng, out, seen = random.Random(seed), [], set()
        keep = set(keep or []) | {"size", "frames", "direction", "preset", "action", "gender"}
        for _ in range(count * 4):
            if len(out) >= min(24, max(1, count)):
                break
            ps = dict(params or {})
            for k, s in b.PARAMS.items():
                if k in keep:
                    continue
                if s.get("enum"):
                    ps[k] = rng.choice(s["enum"])
                elif "min" in s and "max" in s and s.get("type") in ("int", "float") and rng.random() < 0.6:
                    v = rng.uniform(s["min"], s["max"])
                    ps[k] = round(v) if s["type"] == "int" else round(v, 2)
            ed = {"hue": rng.choice([0, 0, -150, -90, -45, 30, 60, 120, 180]), "saturation": rng.choice([0.8, 1.0, 1.0, 1.3]),
                  "outline": rng.choice([0, 0, 1]), "glow": rng.choice([0, 0, 0, 2])}
            sig = repr((sorted(ps.items(), key=str), ed))
            if sig in seen:
                continue
            seen.add(sig)
            try:
                r = self.forge_preview(builder, ps, ed)
            except (StudioError, GenerationError, ValueError):
                continue
            out.append({"params": ps, "edits": ed, "thumb": r["frames"][min(len(r["frames"]) - 1, len(r["frames"]) // 2)]})
        return {"seed": seed, "variants": out}
