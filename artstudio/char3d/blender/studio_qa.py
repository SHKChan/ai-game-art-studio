"""Studio QA step (SOP Step 6), run inside Blender:

  qa : blender -b --factory-startup -P studio_qa.py -- --mode qa --glb X.glb --objects Mage_Body Mage_Staff --result r.json
       (mesh QA on the CLEAN engine GLB, never on the NPR .blend with outline shells)
  rig: blender -b X.blend --factory-startup -P studio_qa.py -- --mode rig --armature ARM_Humanoid --profile unity --result r.json

Writes {"ok": bool, "report": {...}} using the vendored blender-skills qa_check / rig_check.
"""
import argparse
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import bpy  # noqa: E402


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=("qa", "rig"), required=True)
    p.add_argument("--glb")
    p.add_argument("--objects", nargs="*", default=[])
    p.add_argument("--armature", default="ARM_Humanoid")
    p.add_argument("--profile", default=None)
    p.add_argument("--result", required=True)
    a = p.parse_args(argv)
    out = {"ok": False}
    try:
        if a.mode == "qa":
            import qa_check
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.import_scene.gltf(filepath=a.glb)
            reports = {o: qa_check.run(objects=[o], profile=a.profile or "game") for o in a.objects}
            out = {"ok": all(r.get("pass") for r in reports.values()), "report": reports}
        else:
            import rig_check
            r = rig_check.run(armature=a.armature, profile=a.profile or "unity")
            out = {"ok": bool(r.get("pass")), "report": r}
    except Exception as e:  # noqa: BLE001 - the studio reads the error from the result file
        out = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]}
    with open(a.result, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    print("STUDIO_QA_DONE", a.mode, out.get("ok"), flush=True)


main()
