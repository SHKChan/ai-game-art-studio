"""A small software renderer for meshes with vertex colours (what TripoSR writes): OBJ in, sprites out. numpy only.

It exists so that a prop can be turned into directional sprites without Blender. Orthographic camera, one soft key light,
no textures; characters keep using the Blender pipeline (``artstudio.char3d``).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .util import StudioError


def load_obj(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """vertices (N,3), colours (N,3) 0..1, triangles (M,3)."""
    v, f = [], []
    with open(path, encoding="utf-8", errors="replace") as h:
        for line in h:
            if line.startswith("v "):
                x = [float(t) for t in line.split()[1:7]]
                v.append(x + [0.7] * (6 - len(x)))
            elif line.startswith("f "):
                i = [int(t.split("/")[0]) for t in line.split()[1:]]
                f += [[i[0], i[k], i[k + 1]] for k in range(1, len(i) - 1)]
    if not v or not f:
        raise StudioError("The mesh file is empty", code="bad_mesh")
    a, t = np.array(v, np.float32), np.array(f, np.int64)
    t = np.where(t < 0, t + len(a), t - 1)
    if t.min() < 0 or t.max() >= len(a):
        raise StudioError("The mesh file is damaged", code="bad_mesh")
    return a[:, :3], np.clip(a[:, 3:6], 0, 1), t


def _rot(yaw: float, pitch: float) -> np.ndarray:
    y, p = np.radians(yaw), np.radians(pitch)
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return (rx @ ry).astype(np.float32)


def render(v, col, tri, *, yaw: float, pitch: float, size: int, scale: float, light=(0.4, 0.8, 0.55), ambient: float = 0.62) -> Image.Image:
    """One view. +Y is up, the camera looks along -Z. `scale` = pixels per unit, the same for all views of one prop."""
    p = v @ _rot(yaw, pitch).T
    a, b, c = p[tri[:, 0]], p[tri[:, 1]], p[tri[:, 2]]
    nrm = np.cross(b - a, c - a)
    ln = np.linalg.norm(nrm, axis=1, keepdims=True)
    good = ln[:, 0] > 1e-12
    nrm = nrm / np.maximum(ln, 1e-12)
    nrm = np.where(nrm[:, 2:3] < 0, -nrm, nrm)          # two-sided: thin parts of generated meshes are often inside out
    L = np.array(light, np.float32)
    shade = ambient + (1 - ambient) * np.clip(nrm @ (L / np.linalg.norm(L)), 0, 1)
    # splat every triangle as a point cloud dense enough for the raster: simple, vectorised, no per-pixel Python loop
    px = np.stack([p[:, 0] * scale + size / 2, size / 2 - p[:, 1] * scale], 1)
    pa, pb, pc = px[tri[:, 0]], px[tri[:, 1]], px[tri[:, 2]]
    edge = np.maximum.reduce([np.linalg.norm(pb - pa, axis=1), np.linalg.norm(pc - pa, axis=1), np.linalg.norm(pc - pb, axis=1)])
    steps = np.clip(np.ceil(edge * 1.5).astype(int), 1, 4096)
    zbuf = np.full(size * size, -np.inf, np.float32)
    out = np.zeros((size * size, 4), np.uint8)
    for n in np.unique(steps[good]):
        idx = np.nonzero((steps == n) & good)[0]
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        m = i + j <= n
        w1, w2 = (i[m] / n).astype(np.float32), (j[m] / n).astype(np.float32)
        w0 = 1 - w1 - w2
        for part in np.array_split(idx, max(1, len(idx) * len(w0) // 3_000_000 + 1)):
            t = tri[part]
            xy = pa[part, None] * w0[None, :, None] + pb[part, None] * w1[None, :, None] + pc[part, None] * w2[None, :, None]
            z = (p[t[:, 0], 2][:, None] * w0 + p[t[:, 1], 2][:, None] * w1 + p[t[:, 2], 2][:, None] * w2).ravel()
            rgb = (col[t[:, 0]][:, None] * w0[None, :, None] + col[t[:, 1]][:, None] * w1[None, :, None] + col[t[:, 2]][:, None] * w2[None, :, None])
            rgb = (rgb * shade[part, None, None] * 255).reshape(-1, 3)
            x, y = np.floor(xy[..., 0]).astype(int).ravel(), np.floor(xy[..., 1]).astype(int).ravel()
            ok = (x >= 0) & (x < size) & (y >= 0) & (y < size)
            k, z, rgb = (y * size + x)[ok], z[ok], rgb[ok]
            o = np.argsort(z, kind="stable")        # nearest last, so it wins the assignment
            k, z, rgb = k[o], z[o], rgb[o]
            win = z >= zbuf[k]
            k, z, rgb = k[win], z[win], rgb[win]
            out[k, :3] = np.clip(rgb, 0, 255)
            out[k, 3] = 255
            np.maximum.at(zbuf, k, z)
    return Image.fromarray(out.reshape(size, size, 4), "RGBA")


def views(path: Path, count: int = 8, size: int = 64, pitch: float = 25, start: float = 0, up: str = "z", quality: int = 4) -> list[Image.Image]:
    """`count` sprites around the prop at one common scale, first one = front. Rendered larger, then averaged down."""
    v, col, tri = load_obj(path)
    if up == "z":       # TripoSR: +X looks at the camera, +Z is up  →  +Z to the camera, +Y up
        v = v[:, [1, 2, 0]]
    v = v - (v.min(0) + v.max(0)) / 2
    r = float(np.linalg.norm(v[:, [0, 2]], axis=1).max())
    half = max(r, float(np.abs(v[:, 1]).max()) * np.cos(np.radians(pitch)) + r * np.sin(np.radians(abs(pitch))), 1e-6)
    big = size * quality
    out = []
    for i in range(count):
        im = render(v, col, tri, yaw=start + 360 * i / count, pitch=pitch, size=big, scale=big * 0.46 / half)
        a = np.asarray(im).astype(np.float32).reshape(size, quality, size, quality, 4)
        al = a[..., 3:4]
        rgb = (a[..., :3] * al).sum((1, 3)) / np.maximum(1, al.sum((1, 3)))
        on = al.mean((1, 3)) >= 110
        s = np.concatenate([rgb, np.where(on, 255, 0)], -1)
        s[~on[..., 0]] = 0
        out.append(Image.fromarray(np.rint(s).astype(np.uint8), "RGBA"))
    return out


def to_glb(path: Path, up: str = "z") -> bytes:
    """Stored mesh → one .glb file (glTF 2.0: +Y up, front to +Z, vertex colours) for Unity, Godot, Unreal, Cocos and the 3D view."""
    import json
    import struct
    v, col, tri = load_obj(path)
    if up == "z":
        v = v[:, [1, 2, 0]]
    v = (v - (v.min(0) + v.max(0)) / 2).astype("<f4")
    v[:, 1] -= v[:, 1].min()        # stands on the ground
    n = np.cross(v[tri[:, 1]] - v[tri[:, 0]], v[tri[:, 2]] - v[tri[:, 0]]).astype(np.float64)
    nv = np.stack([sum(np.bincount(tri[:, k], n[:, i], len(v)) for k in range(3)) for i in range(3)], 1)
    ln = np.linalg.norm(nv, axis=1, keepdims=True)
    nv = np.where(ln > 1e-12, nv / np.maximum(ln, 1e-12), [0, 1, 0]).astype("<f4")
    c = np.clip(col, 0, 1)
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)       # glTF colours are linear
    rgba = np.concatenate([np.rint(lin * 65535), np.full((len(v), 1), 65535)], 1).astype("<u2")
    parts = [v.tobytes(), nv.tobytes(), rgba.tobytes(), tri.astype("<u4").tobytes()]
    views, at = [], 0
    for i, p in enumerate(parts):
        views.append({"buffer": 0, "byteOffset": at, "byteLength": len(p), "target": 34963 if i == 3 else 34962})
        at += len(p)
    doc = {"asset": {"version": "2.0", "generator": "AI Game Art Studio"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "prop"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "indices": 3, "material": 0}]}],
           "materials": [{"pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": 1}, "doubleSided": True}],
           "buffers": [{"byteLength": at}], "bufferViews": views,
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3", "min": v.min(0).tolist(), "max": v.max(0).tolist()},
                         {"bufferView": 1, "componentType": 5126, "count": len(v), "type": "VEC3"}, {"bufferView": 2, "componentType": 5123, "normalized": True, "count": len(v), "type": "VEC4"},
                         {"bufferView": 3, "componentType": 5125, "count": int(tri.size), "type": "SCALAR"}]}
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    body = b"".join(parts)
    return struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(body)) + struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(body), 0x004E4942) + body
