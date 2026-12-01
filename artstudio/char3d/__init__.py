"""Character 3D pipeline: concept -> four-view -> ComfyUI 3D model -> Blender rig/NPR -> sprite actions -> pixel sprites,
with human review gates (G1-G4). See docs/char3d-pipeline.md; the owner's SOP is docs/char3d/CONCEPT_TO_3D_PIPELINE.md."""
from .service import Char3DService

__all__ = ["Char3DService"]
