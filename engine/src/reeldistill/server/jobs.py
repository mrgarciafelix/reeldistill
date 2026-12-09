"""Background jobs (pipeline runs, downloads, checks) and the event bus that streams their progress to the UI.

Pipeline runs are separate processes (`python -m reeldistill --events …`): a crash in a native library can't take
the app down, and a stop request is a file the pipeline checks between reels. Downloads run in threads.
"""

from __future__ import annotations

import asyncio
import collections
import datetime as dt
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .. import control
from ..store import read_json, write_json
from .hints import hint_for

log = logging.getLogger("reeldistill.server")

STAGE_WEIGHTS = {"fetch": 10, "extract": 25, "understand": 35, "synthesize": 25, "render": 5}
SYNTH_STEPS = [("taxonomy", 0.05), ("assign", 0.15), ("consolidate", 0.40), ("crosscheck", 0.10),
               ("verify", 0.25), ("overview", 0.05)]
STAGE_VERBS = {"fetch": "Downloading", "extract": "Reading", "understand": "Understanding",
               "synthesize": "Building the handbook", "render": "Writing the handbook"}
PIPELINE_KINDS = {"run", "instagram_check", "preflight"}


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


class EventBus:
    """Fan-out of events to every connected UI (Server-Sent Events). publish() is safe from any thread."""

    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()
        self.closed = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def close(self) -> None:
        """End every open event stream (the server is shutting down)."""
        self.closed = True
        self.publish({"type": "bye"})

    def publish(self, event: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                loop.call_soon_threadsafe(_put, q, event)
            except RuntimeError:  # loop closed during shutdown
                pass


def _put(q: asyncio.Queue, event: dict) -> None:
    try:
        q.put_nowait(event)
    except asyncio.QueueFull:
        pass


class Job:
    def __init__(self, kind: str, title: str, collection_id: str = "", meta: dict | None = None):
        self.id = "j" + uuid.uuid4().hex[:10]
        self.kind = kind
        self.title = title
        self.collection_id = collection_id
        self.meta = meta or {}
        self.status = "queued"         # queued | running | done | failed | stopped
        self.created_at = now_iso()
        self.started_at = ""
        self.ended_at = ""
        self.exit_code: int | None = None
        self.message = ""              # one-line outcome
        self.progress: dict[str, Any] = {"label": "", "done": 0, "total": 0, "percent": None}
        self.counters: dict[str, Any] = {}
        self.result: dict[str, Any] = {}
        self.problems: list[dict] = []
        self.failed_items: list[dict] = []
        self.log: collections.deque = collections.deque(maxlen=3000)
        self.stop_event = threading.Event()
        self.proc: subprocess.Popen | None = None
        self.dirty = False

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")

    def snapshot(self, full: bool = False) -> dict:
        data = {
            "id": self.id, "kind": self.kind, "title": self.title, "collection_id": self.collection_id,
            "meta": self.meta, "status": self.status, "created_at": self.created_at, "started_at": self.started_at,
            "ended_at": self.ended_at, "exit_code": self.exit_code, "message": self.message,
            "progress": self.progress, "counters": self.counters, "result": self.result,
            "problems": self.problems, "failed_items": self.failed_items[-200:],
            "log_size": len(self.log),
        }
        data["log"] = list(self.log) if full else list(self.log)[-40:]
        return data


class JobError(RuntimeError):
    pass


class JobManager:
    def __init__(self, bus: EventBus):
        self.bus = bus
        self.jobs: "collections.OrderedDict[str, Job]" = collections.OrderedDict()
        self._lock = threading.RLock()
        self._ticker = threading.Thread(target=self._tick, daemon=True, name="job-ticker")
        self._ticker.start()

    # -- bookkeeping ------------------------------------------------------------
    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def list(self) -> list[Job]:
        return list(self.jobs.values())

    def active(self, kind: str | None = None, collection_id: str | None = None) -> list[Job]:
        return [j for j in self.jobs.values() if j.active and (kind is None or j.kind == kind)
                and (collection_id is None or j.collection_id == collection_id)]

    def _tick(self) -> None:
        while True:
            time.sleep(0.25)
            for job in list(self.jobs.values()):
                if job.dirty:
                    job.dirty = False
                    self.bus.publish({"type": "job", "job": job.snapshot()})

    def touch(self, job: Job, now: bool = False) -> None:
        if now:
            job.dirty = False
            self.bus.publish({"type": "job", "job": job.snapshot()})
        else:
            job.dirty = True

    def add_log(self, job: Job, text: str, level: str = "") -> None:
        text = text.rstrip()
        if not text:
            return
        if not level:
            low = text.lstrip()
            level = "error" if low.startswith("error:") else "warning" if low.startswith("warning:") else "info"
        entry = {"t": round(time.time(), 2), "level": level, "text": text}
        job.log.append(entry)
        self.bus.publish({"type": "log", "job_id": job.id, "line": entry})
        if level in ("error", "warning") or "Hint:" in text:
            hint = hint_for(text)
            if hint and not any(p["title"] == hint["title"] for p in job.problems):
                job.problems.append(dict(hint, text=text[:500], stage=job.progress.get("stage", "")))
                self.touch(job)

    # -- running -------------------------------------------------------------------
    def start(self, job: Job, target: Callable[["JobManager", Job], None],
              on_finish: Callable[[Job], None] | None = None) -> Job:
        with self._lock:
            if job.kind in PIPELINE_KINDS and any(j.kind in PIPELINE_KINDS for j in self.active()):
                busy = next(j for j in self.active() if j.kind in PIPELINE_KINDS)
                raise JobError(f"Another task is running ({busy.title}). Wait for it or stop it first.")
            if job.kind not in PIPELINE_KINDS and self.active(kind=job.kind):
                raise JobError("That's already in progress.")
            self.jobs[job.id] = job
            while len(self.jobs) > 60:  # forget old finished jobs
                old = next((k for k, j in self.jobs.items() if not j.active), None)
                if old is None:
                    break
                self.jobs.pop(old)
        job.status = "running"
        job.started_at = now_iso()
        self.touch(job, now=True)

        def runner() -> None:
            try:
                target(self, job)
                if job.status == "running":
                    job.status = "stopped" if job.stop_event.is_set() else "done"
            except control.Stopped:
                job.status = "stopped"
            except Exception as exc:  # report, don't crash the server
                log.exception("Job %s failed", job.title)
                job.status = "failed"
                job.message = job.message or str(exc)
                self.add_log(job, f"error: {exc}", "error")
            finally:
                job.ended_at = now_iso()
                job.proc = None
                if on_finish:
                    try:
                        on_finish(job)
                    except Exception:
                        log.exception("on_finish failed for %s", job.title)
                self.touch(job, now=True)

        threading.Thread(target=runner, daemon=True, name=f"job-{job.kind}").start()
        return job

    def stop(self, job: Job, ws_root: Path | None = None) -> None:
        job.stop_event.set()
        if ws_root is not None:
            control.request_stop(ws_root)
        self.add_log(job, "Stopping… (finished work is kept)", "info")
        self.touch(job, now=True)
        proc = job.proc
        if proc is not None and ws_root is None:
            kill_tree(proc)
        elif proc is not None:
            def later() -> None:  # the pipeline stops at its next checkpoint; force it after a while
                for _ in range(60):
                    if proc.poll() is not None:
                        return
                    time.sleep(0.5)
                kill_tree(proc)
            threading.Thread(target=later, daemon=True).start()

    def stop_all(self) -> None:
        for job in self.active():
            job.stop_event.set()
            if job.proc is not None:
                kill_tree(job.proc)


# ---------------------------------------------------------------------------
# subprocesses
# ---------------------------------------------------------------------------

def popen_kwargs() -> dict:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        else:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                "REELDISTILL_NO_CONSOLE": "1"})
    env.update(extra or {})
    return env


# ---------------------------------------------------------------------------
# pipeline progress
# ---------------------------------------------------------------------------

def _stage_fraction(job: Job, stage: str) -> float:
    p = job.progress
    state = p.get("stage_states", {}).get(stage)
    if state in ("done", "skipped", "failed"):
        return 1.0
    if state != "running":
        return 0.0
    if stage in ("extract", "understand") and p.get("total"):
        return max(0.0, min(1.0, (p.get("done", 0)) / p["total"]))
    if stage == "synthesize":
        step = p.get("synth_step") or {}
        acc = 0.0
        for name, weight in SYNTH_STEPS:
            if name == step.get("step"):
                total = max(1, step.get("total") or 1)
                return min(1.0, acc + weight * (max(0, (step.get("index") or 1) - 1) + 0.5) / total)
            acc += weight
        return 0.02
    return 0.0


def _percent(job: Job) -> float | None:
    stages = job.progress.get("stages") or []
    if not stages:
        return None
    weights = {s: STAGE_WEIGHTS.get(s, 10) for s in stages}
    total = sum(weights.values()) or 1
    return round(100.0 * sum(weights[s] * _stage_fraction(job, s) for s in stages) / total, 1)


def handle_event(mgr: JobManager, job: Job, ev: dict) -> None:
    kind = ev.get("type")
    p = job.progress
    c = job.counters
    states = p.setdefault("stage_states", {})
    if kind == "run_start":
        p["stages"] = list(ev.get("stages") or [])
        for s in p["stages"]:
            states.setdefault(s, "pending")
    elif kind == "run_stage":
        stage = ev.get("stage", "")
        for s, st in states.items():
            if st == "running" and s != stage:
                states[s] = "done"
        states[stage] = "running"
        p.update(stage=stage, label=f"{STAGE_VERBS.get(stage, stage)}…", done=0, total=0, item="")
        p.pop("waiting", None)
    elif kind == "stage_start":
        stage = ev.get("stage", "")
        if not p.get("stages"):
            p["stages"] = [stage]
        states[stage] = "running"
        p.update(stage=stage, total=int(ev.get("total") or 0), done=0, item="")
        if stage == "fetch":
            p["label"] = "Downloading your saved posts from Instagram…"
        elif stage == "synthesize":
            p["label"] = "Building the handbook…"
        elif stage == "render":
            p["label"] = "Writing the handbook…"
        elif ev.get("total"):
            p["label"] = f"{STAGE_VERBS.get(stage, stage)} reel 1 of {ev['total']}"
        if ev.get("model"):
            c["model"] = ev["model"]
    elif kind == "item_start":
        stage = ev.get("stage", "")
        p.update(stage=stage, item=ev.get("item", ""), total=int(ev.get("total") or 0))
        p["label"] = f"{STAGE_VERBS.get(stage, stage)} reel {ev.get('index')} of {ev.get('total')}"
        p.pop("waiting", None)
    elif kind == "item_done":
        p["done"] = int(ev.get("index") or 0)
        if ev.get("status") == "failed":
            job.failed_items.append({"stage": ev.get("stage"), "item": ev.get("item"), "detail": ev.get("detail", "")})
        if ev.get("stage") == "understand" and ev.get("calls") is not None:
            c["understand_calls"] = ev.get("calls")
            c["understand_cache_hits"] = ev.get("cache_hits")
    elif kind == "fetch_start":
        c.setdefault("downloaded", 0)
        c.setdefault("skipped", 0)
    elif kind == "fetch_file":
        c["downloaded"] = ev.get("downloaded", 0)
        c["skipped"] = ev.get("skipped", 0)
        p["label"] = f"Downloading from Instagram: {c['downloaded']} new files" + (
            f", {c['skipped']} already here" if c["skipped"] else "")
    elif kind == "synth_start":
        c["claims"] = ev.get("claims")
    elif kind == "synth_step":
        p["synth_step"] = {"step": ev.get("step"), "index": ev.get("index"), "total": ev.get("total")}
        label = ev.get("label") or "Building the handbook"
        if (ev.get("total") or 0) > 1:
            label += f" ({ev.get('index')} of {ev.get('total')})"
        p["label"] = label
        p.pop("waiting", None)
    elif kind == "ai_call":
        stage = p.get("stage") or "ai"
        c[f"{stage}_calls"] = ev.get("calls")
        c[f"{stage}_cache_hits"] = ev.get("cache_hits")
    elif kind == "retry":
        p["waiting"] = {"seconds": ev.get("delay"), "since": time.time(), "reason": ev.get("reason", "")}
    elif kind == "stage_end":
        stage = ev.get("stage", "")
        states[stage] = "failed" if ev.get("ok") is False else "done"
        p.pop("waiting", None)
        job.result.setdefault("stages", {})[stage] = {k: v for k, v in ev.items() if k not in ("type", "time")}
        if stage == "fetch" and ev.get("total") is not None:
            c["items"] = ev.get("total")
        if stage == "synthesize" and ev.get("points") is not None:
            c["points"] = ev.get("points")
    elif kind == "preflight_start":
        job.result["checks"] = [dict(chk, status="pending", detail="", fix="", action="none")
                                for chk in ev.get("checks") or []]
    elif kind == "check":
        chk = ev.get("check") or {}
        checks = job.result.setdefault("checks", [])
        for i, old in enumerate(checks):
            if old.get("id") == chk.get("id") and (old.get("status") in ("pending", "running")
                                                     or chk.get("status") != "running"):
                checks[i] = chk
                break
        else:
            checks.append(chk)
        if chk.get("status") == "running":
            p["label"] = f"Checking: {chk.get('label', '')}…"
            p["done"] = sum(1 for x in checks if x.get("status") not in ("pending", "running"))
            p["total"] = len(checks)
    elif kind == "preflight_done":
        job.result["errors"] = ev.get("errors", 0)
        job.result["warnings"] = ev.get("warnings", 0)
    elif kind == "stopped":
        p["stopping"] = True
    elif kind == "exit":
        job.exit_code = ev.get("code")
    p["percent"] = _percent(job)
    mgr.touch(job)


def run_commands(mgr: JobManager, job: Job, ws_root: Path, commands: list[list[str]], overrides: list[str],
                 env: dict[str, str]) -> int:
    """Run reeldistill CLI commands one after another in the workspace, streaming their output into the job."""
    control.clear_stop(ws_root)
    code = 0
    for args in commands:
        if job.stop_event.is_set():
            job.status = "stopped"
            return 130
        cmd = [sys.executable, "-m", "reeldistill", "-w", str(ws_root), "--events"]
        cmd += [f"--set={pair}" for pair in overrides]
        cmd += args
        log.info("Running %s", " ".join(args))
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=child_env(env), cwd=str(ws_root), **popen_kwargs())
        job.proc = proc
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            ev = control.parse_event(line)
            if ev is not None:
                handle_event(mgr, job, ev)
            elif line.strip():
                mgr.add_log(job, line)
        code = proc.wait()
        job.proc = None
        job.exit_code = code
        if code not in (0, None):
            break
    control.clear_stop(ws_root)
    states = job.progress.get("stage_states", {})
    if code == 0:
        for s, st in states.items():
            if st == "running":
                states[s] = "done"
        job.status = "done"
    elif code == 130 or job.stop_event.is_set():
        job.status = "stopped"
        job.message = "Stopped. Everything finished so far is saved."
    else:
        job.status = "failed"
        for s, st in states.items():
            if st == "running":
                states[s] = "failed"
        if not job.message:
            first = job.problems[0]["title"] if job.problems else ""
            job.message = first or "The run stopped because of an error. See the details below."
    job.progress["percent"] = 100.0 if code == 0 else _percent(job)
    mgr.touch(job, now=True)
    return code


def save_run_record(ws_root: Path, job: Job) -> None:
    runs = Path(ws_root) / "state" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    snap = job.snapshot(full=True)
    stamp = (job.started_at or now_iso()).replace(":", "").replace("-", "")
    write_json(runs / f"{stamp}-{job.id}.json", snap)
    summary = {k: snap[k] for k in ("id", "kind", "title", "meta", "status", "started_at", "ended_at", "exit_code",
                                    "message", "counters", "problems", "failed_items", "progress")}
    write_json(Path(ws_root) / "state" / "last_run.json", summary)
    old = sorted(runs.glob("*.json"))
    for p in old[:-20]:
        try:
            p.unlink()
        except OSError:
            pass


def last_run(ws_root: Path) -> dict:
    return read_json(Path(ws_root) / "state" / "last_run.json", {}) or {}
