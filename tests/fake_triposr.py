"""Test double for the TripoSR environment's Python: writes a small two-colour box as mesh.obj. TEST FIXTURE."""
import sys

a = sys.argv
out = a[a.index("--out") + 1]
pts = [(x, y, z) for x in (-.4, .4) for y in (-.3, .3) for z in (-.2, .2)]
faces = [(1, 2, 4, 3), (5, 7, 8, 6), (1, 5, 6, 2), (3, 4, 8, 7), (1, 3, 7, 5), (2, 6, 8, 4)]
with open(out, "w", encoding="utf-8") as f:
    for x, y, z in pts:      # the side towards +X (front) is red, the back is blue
        f.write(f"v {x} {y} {z} {'0.9 0.2 0.2' if x > 0 else '0.2 0.3 0.9'}\n")
    for q in faces:
        f.write("f " + " ".join(map(str, q)) + "\n")
print('RESULT {"vertices": 8, "faces": 12, "device": "test", "is_test_fixture": true}')
