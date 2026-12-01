"""Persistent state of one character's 3D pipeline.

  <project>/characters/<cid>/char3d/pipeline.json   node states, params, outputs (paths relative to char3d/)
  <project>/characters/<cid>/char3d/reviews.jsonl   append-only review log (human decisions)
  <project>/characters/<cid>/char3d/profile.json    character profile (attack_style, weapon, palette, ...)
  <project>/characters/<cid>/char3d/inputs/         concept + submitted input files
  <project>/characters/<cid>/char3d/runs/<run_id>/  one folder per node run

Status rules: auto nodes go pending -> running -> done | failed; gates go pending -> awaiting_review ->
approved | rejected. Re-running a node (or re-submitting an input) marks everything downstream ``stale``;
nodes that are not downstream keep their state (e.g. redoing ``anim_attack`` leaves ``g3_walk`` approved).
"""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

from ..util import StudioError, new_id, now, read_json, write_json
from .graph import DONE, build_graph, descendants

SCHEMA = "char3d.pipeline/1"
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock(path: Path) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(path), threading.RLock())


class Pipeline:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.file = self.root / "pipeline.json"
        self.lock = _lock(self.file)

    # ---------- persistence
    @classmethod
    def create(cls, root: Path, project_id: str, character_id: str, actions: list[str], profile: dict,
               auto_continue: bool = True) -> "Pipeline":
        p = cls(root)
        if p.file.exists():
            raise StudioError("This character already has a 3D pipeline", code="conflict")
        nodes = build_graph(actions)
        data = {"schema": SCHEMA, "project_id": project_id, "character_id": character_id, "actions": list(actions),
                "auto_continue": bool(auto_continue), "created_at": now(), "updated_at": now(),
                "graph": nodes,
                "nodes": {n["id"]: {"status": "pending", "params": {}, "run_id": None, "outputs": {}, "metrics": {},
                                    "checks": {}, "error": None, "is_test_fixture": False, "updated_at": now(),
                                    "history": []} for n in nodes}}
        for d in ("inputs", "runs"):
            (p.root / d).mkdir(parents=True, exist_ok=True)
        write_json(p.root / "profile.json", profile)
        write_json(p.file, data)
        return p

    def load(self) -> dict:
        if not self.file.is_file():
            raise StudioError("This character has no 3D pipeline (create it with char3d create)", code="char3d_missing")
        return read_json(self.file)

    def save(self, data: dict) -> dict:
        data["updated_at"] = now()
        write_json(self.file, data)
        return data

    def profile(self) -> dict:
        f = self.root / "profile.json"
        return read_json(f) if f.is_file() else {}

    def save_profile(self, profile: dict) -> dict:
        write_json(self.root / "profile.json", profile)
        return profile

    # ---------- queries
    @staticmethod
    def node_def(data: dict, nid: str) -> dict:
        for n in data["graph"]:
            if n["id"] == nid:
                return n
        raise StudioError(f"Unknown pipeline node {nid}", code="bad_request")

    @staticmethod
    def deps_done(data: dict, n: dict) -> bool:
        return all(data["nodes"][d]["status"] in DONE for d in n["deps"])

    def runnable(self, data: dict) -> list[str]:
        """Auto nodes that can run now (pending/stale with all dependencies done or approved)."""
        return [n["id"] for n in data["graph"]
                if n["kind"] == "auto" and data["nodes"][n["id"]]["status"] in ("pending", "stale") and self.deps_done(data, n)]

    def open_gates(self, data: dict) -> list[str]:
        """Move gates whose inputs are ready to awaiting_review; return the gates that changed."""
        changed = []
        for n in data["graph"]:
            st = data["nodes"][n["id"]]
            if n["kind"] == "gate" and st["status"] in ("pending", "stale") and self.deps_done(data, n):
                prev = data["nodes"][n["deps"][0]]
                self._set(st, "awaiting_review", "inputs ready")
                st["run_id"] = prev.get("run_id")
                st["is_test_fixture"] = bool(prev.get("is_test_fixture"))
                changed.append(n["id"])
        return changed

    def blocked_on(self, data: dict) -> dict:
        """What the pipeline is waiting for: input nodes to submit, gates to review, failed nodes."""
        out = {"inputs": [], "reviews": [], "rejected": [], "failed": [], "running": []}
        for n in data["graph"]:
            s = data["nodes"][n["id"]]["status"]
            if n["kind"] == "input" and s in ("pending", "stale") and self.deps_done(data, n):
                out["inputs"].append(n["id"])
            elif s == "awaiting_review":
                out["reviews"].append(n["id"])
            elif s == "rejected":
                out["rejected"].append(n["id"])
            elif s == "failed":
                out["failed"].append(n["id"])
            elif s == "running":
                out["running"].append(n["id"])
        return out

    # ---------- transitions
    @staticmethod
    def _set(st: dict, status: str, note: str = "") -> None:
        st["history"].append({"at": now(), "from": st["status"], "to": status, **({"note": note} if note else {})})
        st["history"] = st["history"][-50:]
        st["status"] = status
        st["updated_at"] = now()

    def invalidate_downstream(self, data: dict, nid: str) -> list[str]:
        changed = []
        for d in descendants(data["graph"], nid):
            st = data["nodes"][d]
            if st["status"] not in ("pending", "stale"):
                self._set(st, "stale", f"upstream {nid} changed")
                changed.append(d)
        return changed

    def start(self, data: dict, nid: str) -> str:
        st = data["nodes"][nid]
        run_id = new_id("run")
        st["run_id"] = run_id
        st["error"] = None
        self._set(st, "running")
        return run_id

    def finish(self, data: dict, nid: str, outputs: dict, metrics: dict | None = None, checks: dict | None = None,
               is_test_fixture: bool = False) -> None:
        st = data["nodes"][nid]
        st.update(outputs=outputs, metrics=metrics or {}, checks=checks or {}, is_test_fixture=bool(is_test_fixture))
        self._set(st, "done")

    def fail(self, data: dict, nid: str, code: str, message: str, details: dict | None = None) -> None:
        st = data["nodes"][nid]
        st["error"] = {"code": code, "message": message, **({"details": details} if details else {})}
        self._set(st, "failed", code)

    def rerun(self, data: dict, nid: str, params: dict | None = None) -> list[str]:
        n = self.node_def(data, nid)
        if n["kind"] == "gate":
            raise StudioError("A gate is reviewed, not rerun; rerun the node it shows", code="bad_request")
        st = data["nodes"][nid]
        if st["status"] == "running":
            raise StudioError(f"Node {nid} is running", code="conflict")
        if params:
            st["params"] = {**st["params"], **copy.deepcopy(params)}
        self._set(st, "pending", "rerun requested")
        return self.invalidate_downstream(data, nid)

    def review(self, data: dict, gate: str, decision: str) -> None:
        n = self.node_def(data, gate)
        st = data["nodes"][gate]
        if n["kind"] != "gate":
            raise StudioError(f"{gate} is not a review gate", code="bad_request")
        if st["status"] not in ("awaiting_review", "approved", "rejected"):
            raise StudioError(f"{gate} is not ready for review (status {st['status']})", code="conflict")
        self._set(st, decision)

    # ---------- reviews log
    def append_review(self, rec: dict) -> None:
        f = self.root / "reviews.jsonl"
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def reviews(self, gate: str | None = None) -> list[dict]:
        f = self.root / "reviews.jsonl"
        if not f.is_file():
            return []
        out = []
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if gate is None or r.get("gate") == gate:
                    out.append(r)
        return out
