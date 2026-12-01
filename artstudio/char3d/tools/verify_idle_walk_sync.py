# -*- coding: utf-8 -*-
"""Verify 4-directional Idle <-> Walk alignment (foot ground-line Y, pixel height, zero pop),
generate transition strip + looping 4-dir Idle->Walk GIF, and write engine sprite_atlas_meta.json."""

import argparse
import json
import os
import numpy as np
from PIL import Image, ImageDraw


def _composite_on_bg(im: Image.Image, bg_rgb=(228, 226, 236)) -> Image.Image:
    bg = Image.new("RGBA", im.size, bg_rgb + (255,))
    return Image.alpha_composite(bg, im.convert("RGBA")).convert("RGB")


def _foot_y_and_height(im: Image.Image) -> tuple[int, int]:
    arr = np.array(im.convert("RGBA"))
    ys = np.where(arr[:, :, 3] > 128)[0]
    if len(ys) == 0:
        return 0, 0
    return int(ys.max()), int(ys.max() - ys.min() + 1)


def _load_action_frames(
    renders_dir: str,
    prefix: str,
    directions: list[str],
    frames: int | None = None,
) -> dict[str, list[Image.Image]] | None:
    root = os.path.join(renders_dir, f"{prefix}_seq_pixel")
    if not os.path.isdir(root):
        return None
    out = {}
    for d in directions:
        d_dir = os.path.join(root, d)
        if not os.path.isdir(d_dir):
            return None
        if frames is not None:
            paths = [os.path.join(d_dir, f"{prefix}_{d}_{i:02d}.png") for i in range(frames)]
            if not all(os.path.exists(fp) for fp in paths):
                return None
        else:
            pat_prefix = f"{prefix}_{d}_"
            names = sorted(fn for fn in os.listdir(d_dir) if fn.startswith(pat_prefix) and fn.endswith(".png"))
            if not names:
                return None
            paths = [os.path.join(d_dir, fn) for fn in names]
        out[d] = [Image.open(fp).convert("RGBA") for fp in paths]
    return out


def _measure_action(seq: dict[str, list[Image.Image]], directions: list[str], prefix: str) -> tuple[dict, list[int]]:
    report = {}
    foot_ys = []
    for d in directions:
        ys = [_foot_y_and_height(im)[0] for im in seq[d]]
        hs = [_foot_y_and_height(im)[1] for im in seq[d]]
        foot_ys.extend(ys)
        report[d] = {
            f"{prefix}_foot_y": [min(ys), max(ys)],
            f"{prefix}_px_h": [min(hs), max(hs)],
        }
    return report, foot_ys


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--renders-dir", required=True)
    p.add_argument("--walk-meta", required=True)
    p.add_argument("--directions", nargs="+", default=["down", "left", "right", "up"])
    p.add_argument("--frames", type=int, default=8)
    p.add_argument("--extra-actions", nargs="*", default=["cast:12:false", "attack:12:false", "hit:14:false", "death:10:false"],
                   help="Optional extra actions in name:fps:loop[:frames] format (auto-detected if present)")
    p.add_argument("--action-metas", nargs="*", default=[],
                   help="Optional per-action sprite_meta.json overrides in name:path format (for larger-cell actions like attack)")
    args = p.parse_args()

    action_meta_map: dict[str, dict] = {}
    for spec in args.action_metas:
        if ":" in spec:
            aname, apath = spec.split(":", 1)
            with open(apath, encoding="utf-8") as amf:
                action_meta_map[aname] = json.load(amf)

    with open(args.walk_meta, encoding="utf-8") as mf:
        meta = json.load(mf)
    px_size = int(meta["pixel_size"])
    hd_size = int(meta.get("hd_size", 256))
    ortho_scale = float(meta["ortho_scale"])
    ppu = round(px_size / ortho_scale, 2)

    idle_px = _load_action_frames(args.renders_dir, "idle", args.directions, args.frames)
    walk_px = _load_action_frames(args.renders_dir, "walk", args.directions, args.frames)
    if idle_px is None or walk_px is None:
        raise FileNotFoundError("Missing idle_seq_pixel or walk_seq_pixel frames")

    extra_seqs: dict[str, tuple[dict[str, list[Image.Image]], int, bool]] = {}
    for spec in args.extra_actions:
        parts = spec.split(":")
        name = parts[0]
        fps = int(parts[1]) if len(parts) > 1 else 10
        loop = (parts[2].lower() == "true") if len(parts) > 2 else False
        n_frames = int(parts[3]) if len(parts) > 3 else None
        seq = _load_action_frames(args.renders_dir, name, args.directions, n_frames)
        if seq is not None:
            extra_seqs[name] = (seq, fps, loop)

    foot_report: dict[str, dict] = {d: {} for d in args.directions}
    standing_foot_ys: list[int] = []
    for name, seq in [("idle", idle_px), ("walk", walk_px), *[(k, v[0]) for k, v in extra_seqs.items()]]:
        rep, ys = _measure_action(seq, args.directions, name)
        seq_w = seq[args.directions[0]][0].size[0]
        if name != "death" and seq_w == px_size:
            standing_foot_ys.extend(ys)
        for d in args.directions:
            foot_report[d].update(rep[d])

    for d in args.directions:
        parts_s = [f"{k}_foot_y={foot_report[d][f'{k}_foot_y']} {k}_h={foot_report[d][f'{k}_px_h']}"
                   for k in ["idle", "walk", *extra_seqs.keys()]]
        print(f"SYNC_CHECK {d:5s}: " + " ".join(parts_s), flush=True)

    pivot_y_px = int(round(float(np.median(standing_foot_ys))))
    pivot_x_px = px_size // 2

    # Compute per-action per-direction pivots at native pixel scale so differing-canvas actions
    # (e.g. 144x144 greatsword Attack_Slash at the same 45.85 PPU) align pixel-for-pixel to Idle.
    action_pivots: dict[str, dict[str, tuple[int, int]]] = {}
    for name, seq in [("idle", idle_px), ("walk", walk_px), *[(k, v[0]) for k, v in extra_seqs.items()]]:
        a_w = seq[args.directions[0]][0].size[0]
        if a_w == px_size:
            action_pivots[name] = {d: (pivot_x_px, pivot_y_px) for d in args.directions}
        elif name in action_meta_map and meta.get("framing") and action_meta_map[name].get("framing"):
            a_meta = action_meta_map[name]
            fr_b = meta["framing"]
            fr_a = a_meta["framing"]
            a_ppu = float(a_w) / float(a_meta["ortho_scale"])
            pivs = {}
            for d in args.directions:
                ax = float(pivot_x_px) + (float(fr_b["u_mids"][d]) - float(fr_a["u_mids"][d])) * a_ppu + 0.5 * (a_w - px_size)
                ay = float(pivot_y_px) + (float(fr_a["v_mid"]) - float(fr_b["v_mid"])) * a_ppu + 0.5 * (a_w - px_size)
                pivs[d] = (int(round(ax)), int(round(ay)))
            action_pivots[name] = pivs
        else:
            action_pivots[name] = {d: (a_w // 2, _foot_y_and_height(seq[d][0])[0]) for d in args.directions}

    # 1. Transition verification strip: 4 rows (dirs) x 6 cols (Idle 0, Idle 4, Walk 0, Walk 2, Walk 4, Walk 6) @ 256x256
    cell = px_size * 2
    strip = Image.new("RGB", (cell * 6 + 6, cell * len(args.directions)), (165, 165, 175))
    draw = ImageDraw.Draw(strip)
    for ri, d in enumerate(args.directions):
        samples = [idle_px[d][0], idle_px[d][4], walk_px[d][0], walk_px[d][2], walk_px[d][4], walk_px[d][6]]
        for ci, sim in enumerate(samples):
            xo = ci * cell + (6 if ci >= 2 else 0)
            yo = ri * cell
            strip.paste(_composite_on_bg(sim.resize((cell, cell), Image.Resampling.NEAREST)), (xo, yo))
        # Crisp 1px magenta reference line at foot ground level
        gy = ri * cell + pivot_y_px * 2 + 1
        draw.line([(0, gy), (strip.width - 1, gy)], fill=(215, 55, 130), width=1)
    strip_path = os.path.join(args.renders_dir, "idle_walk_transition_check.png")
    strip.save(strip_path)

    # 2. Live 4-dir Idle -> Walk -> Idle seamless transition GIF (2x2 grid)
    g_cell = max(128, px_size * 2)
    gif_frames = []
    durations = []
    seq = [("idle", i, 125) for i in range(args.frames)] + [("walk", i % args.frames, 100) for i in range(args.frames * 2)]
    for kind, fi, dur in seq:
        src = idle_px if kind == "idle" else walk_px
        canvas = Image.new("RGB", (g_cell * 2, g_cell * 2), (228, 226, 236))
        for idx_d, d in enumerate(args.directions[:4]):
            rr, cc = idx_d // 2, idx_d % 2
            canvas.paste(_composite_on_bg(src[d][fi].resize((g_cell, g_cell), Image.Resampling.NEAREST)), (cc * g_cell, rr * g_cell))
        gif_frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=64))
        durations.append(dur)
    gif_path = os.path.join(args.renders_dir, "idle_to_walk_4dir_x2.gif")
    gif_frames[0].save(gif_path, save_all=True, append_images=gif_frames[1:], duration=durations, loop=0)

    # 2b. Extended all-actions check strip + combined 4-dir showcase GIF + cast speed comparison GIF
    all_strip_path = None
    all_gif_path = None
    cast_cmp_gif_path = None
    if any(k in extra_seqs for k in ("cast", "attack", "hit", "death")):
        has_cast = "cast" in extra_seqs
        has_attack = "attack" in extra_seqs
        has_hit = "hit" in extra_seqs
        has_death = "death" in extra_seqs

        all_sources = {"idle": idle_px, "walk": walk_px}
        for k in ("cast", "attack", "hit", "death"):
            if k in extra_seqs:
                all_sources[k] = extra_seqs[k][0]

        n_dirs = len(args.directions)
        max_h_px = max(
            max(foot_report[d][f"{k}_px_h"][1] for d in args.directions)
            for k in ["idle", "walk", *extra_seqs.keys()]
        )
        strip_row_h = max(cell, max_h_px * 2 + 24)
        strip_gy_off = strip_row_h - (px_size - pivot_y_px) * 2

        sample_cols_per_row: list[list[tuple[str, Image.Image, int, int]]] = []
        for d in args.directions:
            row_items: list[tuple[str, Image.Image, int, int]] = [
                ("idle", idle_px[d][0], 0, cell),
                ("walk", walk_px[d][2], 0, cell),
            ]
            gap_acc = 0
            if has_cast:
                cast_px, _, _ = extra_seqs["cast"]
                cast_n = len(cast_px[d])
                cw = cast_px[d][0].size[0] * 2
                gap_acc += 6
                for ci in (min(2, cast_n - 1), min(5, cast_n - 1), min(7, cast_n - 1), min(9, cast_n - 1)):
                    row_items.append(("cast", cast_px[d][ci], gap_acc, cw))
            elif has_attack:
                atk_px, _, _ = extra_seqs["attack"]
                atk_n = len(atk_px[d])
                aw = atk_px[d][0].size[0] * 2
                gap_acc += 6
                for ai in (min(2, atk_n - 1), min(5, atk_n - 1), min(7, atk_n - 1), min(9, atk_n - 1)):
                    row_items.append(("attack", atk_px[d][ai], gap_acc, aw))
            if has_hit:
                hit_px, _, _ = extra_seqs["hit"]
                hw = hit_px[d][0].size[0] * 2
                gap_acc += 6
                for hi in (1, min(3, len(hit_px[d]) - 1), min(6, len(hit_px[d]) - 1)):
                    row_items.append(("hit", hit_px[d][hi], gap_acc, hw))
            if has_death:
                death_px, _, _ = extra_seqs["death"]
                dw = death_px[d][0].size[0] * 2
                gap_acc += 6
                row_items.append(("death", death_px[d][min(2, len(death_px[d]) - 1)], gap_acc, dw))
                row_items.append(("death", death_px[d][-1], gap_acc, dw))
            sample_cols_per_row.append(row_items)

        total_w = sum(item[3] for item in sample_cols_per_row[0]) + sample_cols_per_row[0][-1][2]
        all_strip = Image.new("RGB", (total_w, strip_row_h * n_dirs), (165, 165, 175))
        all_draw = ImageDraw.Draw(all_strip)
        for ri, d in enumerate(args.directions):
            x_cur = 0
            prev_gap = 0
            for kname, sim, gap, col_w in sample_cols_per_row[ri]:
                x_cur += gap - prev_gap
                prev_gap = gap
                sim_x2 = sim.resize((sim.width * 2, sim.height * 2), Image.Resampling.NEAREST)
                spiv_x, spiv_y = action_pivots[kname][d]
                px_off = x_cur + (col_w // 2 - spiv_x * 2) if kname not in ("attack",) else x_cur
                py_off = ri * strip_row_h + strip_gy_off - spiv_y * 2
                slot_im = Image.new("RGB", (col_w, strip_row_h), (228, 226, 236))
                im_bg = _composite_on_bg(sim_x2)
                paste_x = (col_w // 2 - spiv_x * 2) if col_w != sim_x2.width else 0
                paste_y = strip_gy_off - spiv_y * 2
                slot_im.paste(im_bg, (paste_x, paste_y))
                all_strip.paste(slot_im, (x_cur, ri * strip_row_h))
                x_cur += col_w
            gy = ri * strip_row_h + strip_gy_off + 1
            all_draw.line([(0, gy), (all_strip.width - 1, gy)], fill=(215, 55, 130), width=1)
        all_strip_path = os.path.join(args.renders_dir, "all_actions_sync_check.png")
        all_strip.save(all_strip_path)

        all_seq = [("idle", i, 125) for i in range(args.frames)] + [("walk", i, 100) for i in range(args.frames)]
        if has_cast:
            cast_px, cast_fps, _ = extra_seqs["cast"]
            cast_n = len(cast_px[args.directions[0]])
            all_seq += [("cast", i, int(round(1000.0 / cast_fps))) for i in range(cast_n)]
            all_seq += [("idle", i, 125) for i in range(min(4, args.frames))]
        elif has_attack:
            atk_px, atk_fps, _ = extra_seqs["attack"]
            atk_n = len(atk_px[args.directions[0]])
            all_seq += [("attack", i, int(round(1000.0 / atk_fps))) for i in range(atk_n)]
            all_seq += [("idle", i, 125) for i in range(min(4, args.frames))]
        if has_hit:
            hit_px, hit_fps, _ = extra_seqs["hit"]
            hit_n = len(hit_px[args.directions[0]])
            all_seq += [("hit", i, int(round(1000.0 / hit_fps))) for i in range(hit_n)]
        if has_death:
            death_px, death_fps, _ = extra_seqs["death"]
            death_n = len(death_px[args.directions[0]])
            death_ms = int(round(1000.0 / death_fps))
            all_seq += [("death", i, 700 if i == death_n - 1 else death_ms) for i in range(death_n)]

        max_src_w = max(src[args.directions[0]][0].size[0] for src in all_sources.values())
        g_all_cell = max(g_cell, max_src_w * 2)
        all_gif_frames, all_durs = [], []
        for kind, fi, dur in all_seq:
            src = all_sources[kind]
            canvas = Image.new("RGB", (g_all_cell * 2, g_all_cell * 2), (228, 226, 236))
            for idx_d, d in enumerate(args.directions[:4]):
                rr, cc = idx_d // 2, idx_d % 2
                sim = src[d][fi]
                if sim.width * 2 == g_all_cell and max_src_w == px_size:
                    canvas.paste(_composite_on_bg(sim.resize((g_all_cell, g_all_cell), Image.Resampling.NEAREST)), (cc * g_all_cell, rr * g_all_cell))
                else:
                    sim_x2 = sim.resize((sim.width * 2, sim.height * 2), Image.Resampling.NEAREST)
                    spiv_x, spiv_y = action_pivots[kind][d]
                    anchor_x = g_all_cell // 2
                    anchor_y = g_all_cell - 16
                    quad = Image.new("RGB", (g_all_cell, g_all_cell), (228, 226, 236))
                    quad.paste(_composite_on_bg(sim_x2), (anchor_x - spiv_x * 2, anchor_y - spiv_y * 2))
                    canvas.paste(quad, (cc * g_all_cell, rr * g_all_cell))
            all_gif_frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=64))
            all_durs.append(dur)
        all_gif_path = os.path.join(args.renders_dir, "all_actions_4dir_x2.gif")
        all_gif_frames[0].save(all_gif_path, save_all=True, append_images=all_gif_frames[1:], duration=all_durs, loop=0)

        # Side-by-side Fast Cast (left) vs Normal Cast (right) comparison GIF (down & left views)
        if has_cast:
            cast_px, _, _ = extra_seqs["cast"]
            cast_n = len(cast_px[args.directions[0]])
            if cast_n >= 12:
                fast_idx = [0, 4, 5, 6, 7, 8, 9, 10]
                norm_idx = list(range(cast_n))
                cmp_frames = []
                for ti in range(len(norm_idx) + 4):
                    canvas = Image.new("RGB", (g_cell * 2 + 4, g_cell * 2), (165, 165, 175))
                    fi_fast = fast_idx[ti] if ti < len(fast_idx) else None
                    fi_norm = norm_idx[ti] if ti < len(norm_idx) else None
                    for ri, d in enumerate(("down", "left")):
                        if d not in cast_px:
                            continue
                        im_fast = cast_px[d][fi_fast] if fi_fast is not None else idle_px[d][0]
                        im_norm = cast_px[d][fi_norm] if fi_norm is not None else idle_px[d][0]
                        canvas.paste(_composite_on_bg(im_fast.resize((g_cell, g_cell), Image.Resampling.NEAREST)), (0, ri * g_cell))
                        canvas.paste(_composite_on_bg(im_norm.resize((g_cell, g_cell), Image.Resampling.NEAREST)), (g_cell + 4, ri * g_cell))
                    cmp_frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=64))
                cast_cmp_gif_path = os.path.join(args.renders_dir, "cast_speed_compare_x2.gif")
                cmp_frames[0].save(cast_cmp_gif_path, save_all=True, append_images=cmp_frames[1:], duration=80, loop=0)

    # 3. Engine-ready sprite_atlas_meta.json
    anims = {
        "idle": {
            "fps": 8,
            "loop": True,
            "frames": args.frames,
            "pixel_sheet": "idle_seq_pixel/idle_px_4dir_sheet.png",
            "hd_sheet": "idle_seq_hd/idle_hd_4dir_sheet.png",
        },
        "walk": {
            "fps": 10,
            "loop": True,
            "frames": args.frames,
            "pixel_sheet": "walk_seq_pixel/walk_px_4dir_sheet.png",
            "hd_sheet": "walk_seq_hd/walk_hd_4dir_sheet.png",
        },
    }
    for name, (seq, fps, loop) in extra_seqs.items():
        n_f = len(seq[args.directions[0]])
        a_w = seq[args.directions[0]][0].size[0]
        entry = {
            "fps": fps,
            "loop": loop,
            "frames": n_f,
            "pixel_sheet": f"{name}_seq_pixel/{name}_px_4dir_sheet.png",
            "hd_sheet": f"{name}_seq_hd/{name}_hd_4dir_sheet.png",
        }
        if a_w != px_size:
            entry["cell_size_px"] = [a_w, a_w]
            if name in action_meta_map:
                am = action_meta_map[name]
                a_hd = int(am.get("hd_size", a_w * 4))
                entry["hd_cell_size_px"] = [a_hd, a_hd]
                entry["ortho_scale_m"] = float(am["ortho_scale"])
                entry["pixels_per_meter"] = round(float(a_w) / float(am["ortho_scale"]), 2)
                entry["framing"] = am.get("framing")
            entry["pivot_px_by_dir"] = {d: list(action_pivots[name][d]) for d in args.directions}
            entry["pivot_normalized_by_dir"] = {
                d: [round(action_pivots[name][d][0] / a_w, 4), round(action_pivots[name][d][1] / a_w, 4)]
                for d in args.directions
            }
        if name == "attack" and n_f >= 12:
            entry["segments"] = {
                "windup": [0, 1, 2, 3],
                "slash": [4, 5, 6],
                "recover": [7, 8, 9, 10, 11],
            }
            entry["frame_indices"] = list(range(n_f))
        if name == "cast" and n_f >= 12:
            entry["segments"] = {
                "startup": [0, 1],
                "chant_loop": [2, 3],
                "release": [4, 5, 6, 7, 8, 9, 10, 11],
            }
            entry["frame_indices"] = list(range(n_f))
        if name == "death":
            entry["hold_last_frame"] = True
        anims[name] = entry
        if name == "cast" and n_f >= 12:
            anims["cast_fast"] = {
                "fps": 14,
                "loop": False,
                "frames": 8,
                "frame_indices": [0, 4, 5, 6, 7, 8, 9, 10],
                "pixel_sheet": "cast_seq_pixel/cast_px_4dir_sheet.png",
                "hd_sheet": "cast_seq_hd/cast_hd_4dir_sheet.png",
                "note": "Skips raised-hand chant frames [1,2,3] for quick cast (~0.57s)",
            }
            anims["cast_heavy"] = {
                "fps": 12,
                "loop": False,
                "frames": 16,
                "frame_indices": [0, 1, 2, 3, 2, 3, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
                "pixel_sheet": "cast_seq_pixel/cast_px_4dir_sheet.png",
                "hd_sheet": "cast_seq_hd/cast_hd_4dir_sheet.png",
                "note": "Loops chant frames [2,3] x3 before release (~1.33s); engines may loop chant_loop indefinitely",
            }

    atlas_meta = {
        "pixel_tier": "golden_64x2" if (px_size == 64 or abs(ppu - 45.85) < 1.5) else f"px_{px_size}",
        "recommended_display_scale": 2 if (px_size <= 80 or abs(ppu - 45.85) < 1.5) else 1,
        "cell_size_px": [px_size, px_size],
        "hd_cell_size_px": [hd_size, hd_size],
        "directions": args.directions,
        "frames_per_dir": args.frames,
        "ortho_scale_m": ortho_scale,
        "pixels_per_meter": ppu,
        "pivot_px": [pivot_x_px, pivot_y_px],
        "pivot_normalized": [round(pivot_x_px / px_size, 4), round(pivot_y_px / px_size, 4)],
        "filter_mode": "Nearest",
        "mipmaps": False,
        "framing": meta.get("framing"),
        "animations": anims,
        "measured_bounds": foot_report,
    }
    meta_out = os.path.join(args.renders_dir, "sprite_atlas_meta.json")
    with open(meta_out, "w", encoding="utf-8") as f:
        json.dump(atlas_meta, f, ensure_ascii=False, indent=2)

    print(
        f"ATLAS_SYNC_OK ppu={ppu} pivot_px=({pivot_x_px},{pivot_y_px}) strip={strip_path} "
        f"gif={gif_path} all_strip={all_strip_path} all_gif={all_gif_path} cast_cmp={cast_cmp_gif_path}",
        flush=True,
    )


if __name__ == "__main__":
    main()
