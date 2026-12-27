"""Asynchronous local job queue: progress, cancellation, retry, resumable remote generation,
and an explicit generation budget for unattended batches. Jobs persist as JSON in <workspace>/jobs.

States: queued → running → succeeded | failed | cancelled, plus ``held`` (waits for a person's go, see artstudio.flow).
Two lanes: ``env`` (installs, model downloads: one at a time) and ``main`` (everything else), so a long download never
blocks drawing. The main lane can be paused; running jobs finish. ``priority`` moves a waiting job forward."""
from __future__ import annotations

import logging
import os
import threading
import time
import traceback
from contextvars import ContextVar
from typing import Callable

from .providers.base import Cancelled, GenerationError, JobContext
from .util import StudioError, check_id, new_id, now, read_json, write_json

log = logging.getLogger("artstudio.jobs")
TERMINAL = ("succeeded", "failed", "cancelled")
# Who caused a job: "human" (studio UI / CLI), "agent" (MCP / agent HTTP channel) or "studio" (auto-continue).
ACTOR: ContextVar[str] = ContextVar("artstudio_job_actor", default="human")


class BudgetExceeded(StudioError):
    pass


class Budget:
    """Counts generation calls to providers that cost inference (ComfyUI/Codex/...)."""

    def __init__(self, limit: int | None, used: int = 0):
        self.limit, self.used = limit, used
        self.lock = threading.Lock()

    def spend(self, n: int = 1):
        with self.lock:
            if self.limit is not None and self.used + n > self.limit:
                raise BudgetExceeded(f"Generation budget exhausted ({self.used}/{self.limit}); raise 'budget' to continue.")
            self.used += n


class JobQueue:
    EDITABLE = ("provider_id", "workflow_id", "params", "note", "count", "action_ids")

    def __init__(self, ws, handlers: dict[str, Callable], workers: int = 2, hold: Callable | None = None,
                 on_delete: Callable | None = None):
        self.ws = ws
        self.dir = ws.root / "jobs"
        self.handlers = handlers
        self.hold, self.on_delete = hold, on_delete
        self.ctx: dict[str, JobContext] = {}
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.waiting: dict[str, tuple[str, int, float]] = {}      # jid -> (lane, priority, created_at)
        self._cache: dict[str, tuple[int, dict]] = {}
        self.paused = self._state_file().is_file() and bool(self._read_state().get("paused"))
        self._load()
        lanes = ["main"] * workers + ["env"]
        self.threads = [threading.Thread(target=self._worker, args=(lane,), daemon=True, name=f"job-{lane}-{i}") for i, lane in enumerate(lanes)]
        for t in self.threads:
            t.start()

    # ---------- persistence
    def _path(self, jid):
        return self.dir / f"{check_id(jid, 'job id')}.json"

    def _state_file(self):
        return self.ws.root / "flow" / "queue.json"

    def _read_state(self) -> dict:
        try:
            return read_json(self._state_file())
        except (OSError, ValueError):
            return {}

    def _save(self, job):
        job["updated_at"] = now()
        write_json(self._path(job["id"]), job)

    @staticmethod
    def lane(kind: str) -> str:
        return "env" if kind.startswith("env_") else "main"

    def _enqueue(self, job) -> None:
        with self.cond:
            self.waiting[job["id"]] = (self.lane(job["kind"]), int(job.get("priority") or 0), job["created_at"])
            self.cond.notify_all()

    def _load(self):
        for f in sorted(self.dir.glob("*.json")):
            try:
                job = read_json(f)
            except ValueError:
                continue
            if job["status"] in ("queued", "running"):
                # Resumable if the provider stored remote state (e.g. ComfyUI prompt_id); else re-queue cleanly.
                job["status"] = "queued"
                job.setdefault("log", []).append({"at": now(), "msg": "re-queued after restart" + (" (resuming remote job)" if job.get("state", {}).get("prompt_id") else "")})
                self._save(job)
                self._enqueue(job)

    def get(self, jid) -> dict:
        p = self._path(jid)
        if not p.exists():
            raise StudioError("Unknown job")
        return read_json(p)

    def list(self, limit: int = 100, project_id: str | None = None) -> list[dict]:
        """Newest first. Files are re-read only when they changed (the UI polls this every second or two)."""
        cache, jobs = {}, []
        with os.scandir(self.dir) as it:
            for e in it:
                if not e.name.endswith(".json") or e.name.startswith("."):
                    continue
                try:
                    m = e.stat().st_mtime_ns
                    old = self._cache.get(e.name)
                    job = old[1] if old and old[0] == m else read_json(e.path)
                except (OSError, ValueError):       # deleted or replaced this very moment
                    continue
                cache[e.name] = (m, job)
                jobs.append(job)
        self._cache = cache
        if project_id:
            jobs = [j for j in jobs if j.get("project_id") == project_id]
        return [dict(j) for j in sorted(jobs, key=lambda j: j["created_at"], reverse=True)[:limit]]

    # ---------- API
    def submit(self, kind: str, params: dict, project_id: str | None = None, budget: int | None = None,
               max_attempts: int = 1, label: str = "", rerun_of: str | None = None) -> dict:
        if kind not in self.handlers:
            raise StudioError(f"Unknown job kind {kind}")
        if kind.startswith("batch") and budget is None:
            raise StudioError("Batch jobs require an explicit generation budget (budget=N).")
        by = ACTOR.get()
        held = bool(self.hold and self.hold(kind, params, by))
        job = {"id": new_id("job"), "kind": kind, "label": label or kind, "project_id": project_id, "params": params,
               "status": "held" if held else "queued", "progress": 0.0,
               "message": "waiting for your go" if held else "queued", "result": None, "error": None,
               "attempts": 0, "max_attempts": max(1, int(max_attempts)), "budget": budget, "budget_used": 0, "priority": 0,
               "state": {}, "log": [], "by": by, "created_at": now(), "updated_at": now(),
               **({"rerun_of": rerun_of} if rerun_of else {})}
        self._save(job)
        if not held:
            self._enqueue(job)
        return job

    def cancel(self, jid) -> dict:
        with self.lock:
            job = self.get(jid)
            if job["status"] in TERMINAL:
                return job
            ctx = self.ctx.get(jid)
            if ctx:
                ctx.cancel_event.set()
                job["message"] = "cancelling..."
            else:
                self.waiting.pop(jid, None)
                job["status"] = "cancelled"
                job["message"] = "cancelled before start"
                job["finished_at"] = now()
            self._save(job)
            return job

    def retry(self, jid) -> dict:
        job = self.get(jid)
        if job["status"] not in ("failed", "cancelled"):
            raise StudioError("Only failed or cancelled jobs can be retried")
        job.update(status="queued", error=None, progress=0.0, message="retry queued", max_attempts=job["attempts"] + 1)
        if job.get("error_code") not in ("timeout", "unreachable"):
            job["state"] = {}
        self._save(job)
        self._enqueue(job)
        return job

    # ---------- control (AI flow page)
    def queue_state(self) -> dict:
        with self.lock:
            return {"paused": self.paused, "waiting": len(self.waiting), "running": len(self.ctx),
                    "held": sum(1 for j in self.list(10**6) if j["status"] == "held")}

    def pause(self, on: bool) -> dict:
        """Stop starting jobs of the main lane (installs go on; jobs already running finish)."""
        with self.cond:
            self.paused = bool(on)
            write_json(self._state_file(), {"paused": self.paused})
            self.cond.notify_all()
        return self.queue_state()

    def release(self, jid) -> dict:
        with self.lock:
            job = self.get(jid)
            if job["status"] != "held":
                raise StudioError("This job is not waiting for a go", code="bad_request")
            job.update(status="queued", message="queued", released_at=now())
            self._save(job)
        self._enqueue(job)
        return job

    def prioritize(self, jid) -> dict:
        with self.cond:
            job = self.get(jid)
            if jid not in self.waiting:
                raise StudioError("Only waiting jobs can be moved forward", code="bad_request")
            job["priority"] = max((p for _, p, _ in self.waiting.values()), default=0) + 1
            self._save(job)
            self._enqueue(job)
        return job

    def _patched(self, job: dict, patch: dict) -> dict:
        bad = set(patch) - set(self.EDITABLE)
        if bad:
            raise StudioError(f"These job fields cannot be changed: {sorted(bad)}", code="bad_request")
        params = dict(job["params"])
        for k, v in patch.items():
            if k == "params" and not isinstance(v, dict):
                raise StudioError("params must be a JSON object", code="bad_request")
            if k != "params" and k not in params and k in ("count", "action_ids"):
                continue
            params[k] = v
        return params

    def edit(self, jid, patch: dict, budget: int | None = None) -> dict:
        """Change a job that has not started (generator, workflow, parameters, note, budget)."""
        with self.lock:
            job = self.get(jid)
            if job["status"] not in ("held", "queued") or jid in self.ctx:
                raise StudioError("Only jobs that have not started can be changed; use 'Run again with changes'", code="bad_request")
            job["params"] = self._patched(job, patch)
            if budget is not None:
                job["budget"] = max(0, int(budget))
            job["log"].append({"at": now(), "msg": "changed before start: " + ", ".join(sorted(patch))})
            self._save(job)
            return job

    def rerun(self, jid, patch: dict | None = None, budget: int | None = None) -> dict:
        """A new job with the same parameters plus changes; the old one stays as it was."""
        old = self.get(jid)
        return self.submit(old["kind"], self._patched(old, patch or {}), old.get("project_id"),
                           old["budget"] if budget is None else max(0, int(budget)), 1, old["label"], rerun_of=jid)

    def clear(self, older_than_days: float = 0, statuses=TERMINAL) -> dict:
        """Delete finished job records (never waiting or running ones)."""
        end, n = now() - older_than_days * 86400, 0
        for j in self.list(10**6):
            if j["status"] in TERMINAL and j["status"] in statuses and (j.get("finished_at") or j["updated_at"]) <= end:
                self._path(j["id"]).unlink(missing_ok=True)
                if self.on_delete:
                    self.on_delete(j["id"])
                n += 1
        return {"deleted": n}

    def wait(self, jid, timeout: float = 120.0) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            j = self.get(jid)
            if j["status"] in TERMINAL:
                return j
            time.sleep(0.05)
        raise TimeoutError(f"job {jid} did not finish in {timeout}s")

    # ---------- worker
    def _next(self, lane: str) -> str:
        with self.cond:
            while True:
                if lane != "main" or not self.paused:
                    mine = [(-p, t, j) for j, (ln, p, t) in self.waiting.items() if ln == lane]
                    if mine:
                        jid = min(mine)[2]
                        del self.waiting[jid]
                        self.ctx[jid] = JobContext()     # taken: cancel and edit see it as started
                        return jid
                self.cond.wait()

    def _worker(self, lane: str):
        while True:
            jid = self._next(lane)
            try:
                self._run(jid)
            except Exception:  # noqa: BLE001
                log.error("job crashed id=%s %s", jid, traceback.format_exc())
            finally:
                self.ctx.pop(jid, None)

    def _run(self, jid):
        job = self.get(jid)
        if job["status"] != "queued":
            return
        handler = self.handlers[job["kind"]]
        last_save = [0.0]

        def progress(frac, msg):
            job["progress"] = round(frac, 4) if frac is not None else job["progress"]
            job["message"] = msg
            if time.time() - last_save[0] > 0.25:
                last_save[0] = time.time()
                job["state"], job["trace"] = ctx.state, ctx.trace
                self._save(job)

        ctx = self.ctx.get(jid) or JobContext()
        ctx._progress = progress
        ctx.job_id = jid
        ctx.state = dict(job.get("state") or {})
        ctx.trace = list(job.get("trace") or [])
        self.ctx[jid] = ctx
        budget = Budget(job.get("budget"), job.get("budget_used", 0))
        while True:
            job["attempts"] += 1
            job.update(status="running", started_at=now(), message="running", error=None)
            self._save(job)
            try:
                ctx.check_cancel()
                result = handler(job["params"], ctx, budget, job)
                job.update(status="succeeded", progress=1.0, result=result, message="done")
                break
            except Cancelled as e:
                job.update(status="cancelled", message=str(e))
                break
            except BudgetExceeded as e:
                job.update(status="failed", error=str(e), error_code="budget_exceeded", message="budget exceeded")
                break
            except GenerationError as e:
                job.update(status="failed", error=str(e), error_code=e.code, error_details=e.details, message=e.code)
                if e.retryable and job["attempts"] < job["max_attempts"]:
                    job["log"].append({"at": now(), "msg": f"attempt {job['attempts']} failed ({e.code}); retrying"})
                    time.sleep(min(5, 0.5 * job["attempts"]))
                    continue
                break
            except (StudioError, ValueError, OSError, KeyError) as e:
                job.update(status="failed", error=str(e), error_code=getattr(e, "code", None) or "error", message="failed")
                break
            finally:
                job["budget_used"] = budget.used
                job["state"], job["trace"] = ctx.state, ctx.trace
        job["finished_at"] = now()
        self._save(job)
        self.ctx.pop(jid, None)
        log.info("job finished id=%s kind=%s status=%s", jid, job["kind"], job["status"])
