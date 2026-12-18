"""Jobs of the GUI: every App call the page starts runs on a worker thread, as a Job with an append-only event log.

Lanes keep the PC's engines few (at most 8 in all, never suspended):

    light   lookups, frame data from files, replay statistics, reports: side by side (LIGHT_AT_ONCE)
    scene   anything that runs engines inside this process (engine scenes, the matchup sheet, the engine tools): one
            job at a time, with at most SCENE_CAP scenes kept between jobs (SCENE_ENGINES while a job runs)
    heavy   setup, measuring, analysis packs, downloads, imports: one job at a time; their work is done by child
            processes, each with at most CHILD_ENGINES engines

Every child process, whatever lane started it, runs under one gate (JobManager.gate), so two never measure at once; a
scene job that needs more than SCENE_ENGINES engines (BIG_TOOLS) takes the same gate for its whole run.

Cancel: a queued job just leaves; a running one gets its children ended as a tree, its waiting prompts released, its
engines aborted when it is the scene lane's (ssbm.engine.felk.abort_all: the call in flight raises), and the
console raises JobCancelled at its next line. The last KEEP jobs stay in memory; nothing is written to disk.
"""
from __future__ import annotations

import itertools
import os
import subprocess
import sys
import threading
import time
import traceback

from .. import console as C

LIGHT_AT_ONCE = 4
SCENE_CAP = 2            # engine scenes kept open between questions (ssbm.mcp.tools.SCENE_CAP)
SCENE_ENGINES = 4        # the most the scene lane runs at once, outside BIG_TOOLS
CHILD_ENGINES = 4        # the most one child process is started with (--workers)
BIG_TOOLS = ("ledgedash",)          # tools that open one engine per legal stage (6)
KEEP = 50
LANES = ("light", "scene", "heavy")
FINAL = ("done", "error", "cancelled")


class Job:
    def __init__(self, jid: str, kind: str, title: str, lane: str, meta: dict | None = None):
        self.id, self.kind, self.title, self.lane = jid, kind, title, lane
        self.meta = meta or {}
        self.state = "queued"
        self.created = time.time()
        self.started: float | None = None
        self.ended: float | None = None
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.cancel = threading.Event()
        self.children: list[subprocess.Popen] = []
        self.prompts: dict[str, dict] = {}
        self.thread: threading.Thread | None = None
        self._pid = itertools.count(1)

    # ---- events ------------------------------------------------------------------------------------------------------
    def emit(self, etype: str, /, **data) -> dict:
        with self.cond:
            ev = {"n": len(self.events) + 1, "type": etype, **data}
            self.events.append(ev)
            self.cond.notify_all()
        return ev

    def set_state(self, state: str, note: str = "") -> None:
        with self.cond:
            if self.state in FINAL:
                return
            self.state = state
            if state == "running" and self.started is None:
                self.started = time.time()
            if state in FINAL:
                self.ended = time.time()
        self.emit("state", state=state, **({"note": note} if note else {}))

    def after(self, n: int, wait: float = 0.0) -> list[dict]:
        """Events after number n; waits up to `wait` seconds for the first when there is none yet."""
        with self.cond:
            if len(self.events) <= n and wait > 0 and self.state not in FINAL:
                self.cond.wait(wait)
            return self.events[n:]

    def public(self) -> dict:
        with self.cond:                          # prompt() adds under the same lock
            waiting = [p["id"] for p in self.prompts.values() if not p["event"].is_set()]
        return {"id": self.id, "kind": self.kind, "title": self.title, "lane": self.lane, "state": self.state,
                "events": len(self.events), "seconds": round((self.ended or time.time()) - (self.started or time.time()), 1),
                "created": self.created, "meta": self.meta,
                "waiting": waiting}

    # ---- prompts -----------------------------------------------------------------------------------------------------
    def prompt(self, kind: str, text: str, **data):
        """Show a question on the page and wait for its reply. Raises JobCancelled when the job is stopped."""
        pid = f"p{next(self._pid)}"
        p = {"id": pid, "kind": kind, "event": threading.Event(), "value": None}
        with self.cond:
            self.prompts[pid] = p
        self.emit("prompt", id=pid, kind=kind, text=text, **data)
        self.set_waiting(True)
        try:
            while not p["event"].wait(0.25):
                if self.cancel.is_set():
                    raise C.JobCancelled()
        finally:
            self.set_waiting(False)
        if self.cancel.is_set():
            raise C.JobCancelled()
        return p["value"]

    def set_waiting(self, on: bool) -> None:
        with self.cond:
            if self.state in ("running", "waiting"):
                self.state = "waiting" if on else "running"
        self.emit("state", state=self.state)

    def reply(self, pid: str, value, shown: str = "") -> bool:
        p = self.prompts.get(pid)
        if p is None or p["event"].is_set():
            return False
        p["value"] = value
        self.emit("reply", id=pid, text=shown)
        p["event"].set()
        return True


def kill_tree(proc: subprocess.Popen) -> None:
    """End a child process and everything it started (measuring starts engines; a pack starts workers)."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=20,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            proc.kill()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except OSError:
            pass


def adopt(proc: subprocess.Popen) -> None:
    """Tie a child to this process's life on Windows (a job object that ends its processes when this one is gone,
    however it goes), so closing the app's window never leaves a measuring run behind. Best effort."""
    if os.name != "nt":
        return
    try:
        import ctypes
        import ctypes.wintypes as wt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wt.HANDLE
        k32.OpenProcess.restype = wt.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        global _JOB
        if _JOB is None:
            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

            class Extended(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = Extended()
            info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            _JOB = job                                              # kept open for as long as this process lives
        h = k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)       # PROCESS_TERMINATE | PROCESS_SET_QUOTA
        if h:
            k32.AssignProcessToJobObject(_JOB, h)
            k32.CloseHandle(wt.HANDLE(h))
    except Exception:  # noqa: BLE001 - only a safety net; cancel and quit end children themselves
        pass


_JOB = None


def abort_engines() -> int:
    """End every engine this process has open, so a call waiting on one raises (nothing is loaded for it)."""
    felk = sys.modules.get("ssbm.engine.felk")
    return felk.abort_all() if felk is not None and hasattr(felk, "abort_all") else 0


def close_kept_engines(keep: str = "") -> None:
    """Close the engines the tools keep between calls, except the family the next call uses (keep: "scenes" |
    "exchange" | ""), so the scene lane never holds more than SCENE_ENGINES."""
    tools = sys.modules.get("ssbm.mcp.tools")
    exchange = sys.modules.get("ssbm.analysis.exchange")
    if tools is not None and keep != "scenes":
        tools.close_engines()
    if exchange is not None and keep != "exchange" and hasattr(exchange, "close_all"):
        try:
            exchange.close_all()
        except Exception:  # noqa: BLE001
            pass


def make_room(tool: str) -> None:
    close_kept_engines("scenes" if tool == "engine_scene" else "exchange" if tool == "exchange" else "")


class JobManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.gate = threading.RLock()            # one child process (or one BIG_TOOLS scene job) at a time
        self._ids = itertools.count(1)
        self._light = threading.Semaphore(LIGHT_AT_ONCE)
        self._queues = {"scene": [], "heavy": []}
        self._wake = {"scene": threading.Condition(), "heavy": threading.Condition()}
        self._closed = False
        for lane in self._queues:
            threading.Thread(target=self._lane, args=(lane,), name=f"gui-{lane}", daemon=True).start()

    # ---- starting ----------------------------------------------------------------------------------------------------
    def submit(self, kind: str, title: str, lane: str, fn, meta: dict | None = None, console=None) -> Job:
        """fn(job) runs on a worker thread with console(job) as the thread's console (ssbm.app.console.current)."""
        assert lane in LANES, lane
        with self.lock:
            job = Job(f"j{next(self._ids)}", kind, title, lane, meta)
            self.jobs[job.id] = job
            for old in [j for j in self.jobs.values() if j.state in FINAL][:-KEEP]:
                self.jobs.pop(old.id, None)
        job.fn, job.console = fn, console
        job.emit("state", state="queued")
        if lane == "light":
            job.thread = threading.Thread(target=self._run_light, args=(job,), name=f"gui-{job.id}", daemon=True)
            job.thread.start()
        else:
            with self._wake[lane]:
                self._queues[lane].append(job)
                self._wake[lane].notify()
        return job

    def _run_light(self, job: Job) -> None:
        with self._light:
            self._run(job)

    def _lane(self, lane: str) -> None:
        wake = self._wake[lane]
        while True:
            with wake:
                while not self._queues[lane] and not self._closed:
                    wake.wait(1.0)
                if self._closed:
                    return
                job = self._queues[lane].pop(0)
            job.thread = threading.current_thread()
            self._run(job)

    def _run(self, job: Job) -> None:
        if job.cancel.is_set() or job.state in FINAL:
            job.set_state("cancelled")
            return
        from .guiconsole import GuiConsole
        con = (job.console or GuiConsole)(job, self)
        token = C.current.set(con)
        big = job.lane == "scene" and job.meta.get("tool") in BIG_TOOLS
        held = False
        final = "error"
        try:
            if big:
                job.set_state("queued", "waiting for a measuring run to finish")
                while not self.gate.acquire(timeout=0.25):
                    if job.cancel.is_set():
                        raise C.JobCancelled()
                held = True
            job.set_state("running")
            if job.lane == "scene":
                make_room(job.meta.get("tool") or "engine_scene")
            with con:
                job.fn(job)
            final = "cancelled" if job.cancel.is_set() else "done"
        except C.JobCancelled:
            final = "cancelled"
        except Exception as e:  # noqa: BLE001 - shown on the page; the app keeps running
            if job.cancel.is_set():
                final = "cancelled"
            else:
                job.emit("error", text=f"{type(e).__name__}: {e}", detail=traceback.format_exc()[-4000:])
        finally:
            # cleaned up before the final state is set: a job that reads as finished has no child or engine left
            C.current.reset(token)
            if held:
                self.gate.release()
            for p in list(job.children):
                kill_tree(p)
            if job.lane == "scene" and final != "done":
                close_kept_engines()             # what a cancel or an error left behind is not reused
                abort_engines()
            job.set_state(final)

    # ---- stopping ----------------------------------------------------------------------------------------------------
    def cancel(self, job: Job) -> None:
        if job.state in FINAL:
            return
        job.cancel.set()
        with self._wake.get(job.lane, threading.Condition()):
            q = self._queues.get(job.lane, [])
            if job in q:
                q.remove(job)
                job.set_state("cancelled")
                return
        for p in list(job.children):
            threading.Thread(target=kill_tree, args=(p,), daemon=True).start()
        if job.lane == "scene":
            threading.Thread(target=self._abort_until_done, args=(job,), daemon=True).start()

    def _abort_until_done(self, job: Job) -> None:
        """An engine that was still starting when the job was cancelled is ended as soon as it exists."""
        t0 = time.time()
        while job.state not in FINAL and time.time() - t0 < 180:
            abort_engines()
            time.sleep(0.2)

    def snapshot(self) -> list[Job]:
        with self.lock:                          # submit adds and prunes under the lock
            return list(self.jobs.values())

    def running(self) -> list[Job]:
        return [j for j in self.snapshot() if j.state not in FINAL]

    def close(self) -> None:
        """Quit: stop everything that runs and wait a moment for the threads to let go."""
        self._closed = True
        for j in self.running():
            self.cancel(j)
        t0 = time.time()
        while self.running() and time.time() - t0 < 8:
            time.sleep(0.1)
        for j in list(self.jobs.values()):
            for p in list(j.children):
                kill_tree(p)
