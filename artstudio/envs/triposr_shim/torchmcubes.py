"""Drop-in replacement for ``torchmcubes`` (used by TripoSR) built on scikit-image.

torchmcubes has to be compiled with CUDA and C++ build tools, which is the usual reason a TripoSR install fails on
Windows. TripoSR only calls ``marching_cubes(volume, threshold)`` and then swaps the vertex axes [2, 1, 0], so this
returns vertices in torchmcubes' (k, j, i) order. It runs on the CPU (about a second at resolution 256).
"""
import numpy as np
import torch
from skimage import measure


def marching_cubes(vol, thresh):
    v = vol.detach().cpu().numpy().astype(np.float32)
    if not (v.min() < thresh < v.max()):
        raise RuntimeError("No surface found: the model saw no object in this picture (check that the background was removed)")
    # values above the threshold are inside the object; this direction gives outward-facing triangles after the swap
    verts, faces, _, _ = measure.marching_cubes(v, level=float(thresh), gradient_direction="ascent", allow_degenerate=False)
    return torch.from_numpy(verts[:, ::-1].copy()), torch.from_numpy(faces.astype(np.int64))
