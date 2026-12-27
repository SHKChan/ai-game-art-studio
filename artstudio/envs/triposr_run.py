"""Runs inside the TripoSR environment (its own Python): one RGBA image → one mesh with vertex colours.

    python triposr_run.py --repo DIR --weights DIR --image in.png --out mesh.obj [--device auto] [--resolution 192]
    python triposr_run.py --repo DIR --check        # imports + torch / CUDA report as JSON, no model needed
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--weights")
    ap.add_argument("--image")
    ap.add_argument("--out")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--resolution", type=int, default=192)
    ap.add_argument("--chunk", type=int, default=8192)
    ap.add_argument("--foreground", type=float, default=0.85)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, a.repo)
    sys.path.insert(0, os.path.join(HERE, "triposr_shim"))
    import numpy as np
    import torch
    from PIL import Image
    from tsr.system import TSR
    from tsr.utils import resize_foreground
    cuda = torch.cuda.is_available()
    if a.check:
        import torchmcubes
        g = torch.linspace(-1, 1, 32)
        x, y, z = torch.meshgrid(g, g, g, indexing="ij")
        v, f = torchmcubes.marching_cubes(x * x + y * y + z * z - 0.5, 0.0)
        print("RESULT " + json.dumps({"torch": torch.__version__, "cuda": cuda, "gpu": torch.cuda.get_device_name(0) if cuda else None,
                                      "mesh_ok": len(v) > 100 and len(f) > 100}))
        return
    device = "cuda:0" if (a.device == "cuda" or a.device == "auto" and cuda) else "cpu"
    print(f"STEP loading model on {device}", flush=True)
    model = TSR.from_pretrained(a.weights, config_name="config.yaml", weight_name="model.ckpt")
    model.renderer.set_chunk_size(a.chunk)
    model.to(device)
    im = resize_foreground(Image.open(a.image).convert("RGBA"), a.foreground)
    arr = np.asarray(im).astype(np.float32) / 255.0
    rgb = arr[:, :, :3] * arr[:, :, 3:4] + (1 - arr[:, :, 3:4]) * 0.5
    im = Image.fromarray((rgb * 255).astype(np.uint8))
    print("STEP building the shape", flush=True)
    with torch.no_grad():
        codes = model([im], device=device)
    print("STEP extracting the mesh", flush=True)
    mesh = model.extract_mesh(codes, True, resolution=a.resolution)[0]
    mesh.export(a.out)
    print("RESULT " + json.dumps({"vertices": len(mesh.vertices), "faces": len(mesh.faces), "device": device}), flush=True)


if __name__ == "__main__":
    main()
