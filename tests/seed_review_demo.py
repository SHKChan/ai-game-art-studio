"""Seed a workspace with things to review (TEST FIXTURES, not art) for UI work and tests/ui_playwright.py:
a 3D-pipeline character driven by tests/fake_blender.py + a stubbed Pixal3D call up to the G3 gates, and a batch of
Pixel Forge assets submitted for review.

    ARTSTUDIO_WORKSPACE=<empty dir> python tests/seed_review_demo.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_char3d import FakeComfy, fourview_sheet, weapon_image  # noqa: E402

from artstudio import ops  # noqa: E402
from artstudio.config import load_config  # noqa: E402
from artstudio.service import Studio  # noqa: E402


def seed(s: Studio, name: str = "Review demo") -> dict:
    import artstudio.char3d.service as svc
    svc.ComfyRunner = lambda cfg, prov: FakeComfy()
    s.cfg.blender_bin = f"{sys.executable} {ROOT / 'tests' / 'fake_blender.py'}"
    pid = s.ws.create_project(name)["id"]
    tmp = s.ws.root / "tmp" / "seed"
    tmp.mkdir(parents=True, exist_ok=True)
    c3 = s.char3d
    cid = c3.create(pid, "Witch (test fixture)", ROOT / "samples" / "knight" / "idle" / "poster.png",
                    actions=["cast", "hit"], auto_continue=False)["character_id"]
    c3.submit(pid, cid, "fourview", {"sheet": fourview_sheet(tmp / "fourview.png"), "weapon": weapon_image(tmp / "staff.png")},
              is_test_fixture=True)
    c3.run(pid, cid)
    for gate in ("g1_fourview", "g2_model"):
        ops.call(s, "char3d_review", {"project": pid, "character": cid, "gate": gate, "decision": "approved"}, human=True)
        c3.run(pid, cid)
    fx = [s.procedural(pid, b, p, n)["id"] for b, p, n in
          (("fireball", {}, "Fireball"), ("heal", {"color": "gold"}, "Heal (gold)"), ("frost_nova", {}, "Frost nova"))]
    s.request_review(pid, fx, "Three skill effects, default colours")
    return {"project": pid, "character": cid, "assets": fx,
            "gates": [x["gate"] for x in s.review_queue(pid) if x["kind"] == "char3d"]}


if __name__ == "__main__":
    st = Studio(load_config(), workers=1)
    print(seed(st), flush=True)
    os._exit(0)
