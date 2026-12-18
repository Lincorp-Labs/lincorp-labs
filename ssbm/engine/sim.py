"""SimEngine: an Engine backed by melee-sim-light (ssbm.sim) instead of Dolphin, with the same protocol and API.

    eng = launch_engine(spec, backend="sim")      # or "dolphin"; default: SSBM_ENGINE, else DEFAULT_BACKEND
    eng.wait_for_match(); eng.run(...); eng.save("root"); ...

The worker (ssbm/sim/worker.py) runs in WSL (distro SSBM_WSL_DISTRO, default Ubuntu-24.04), started hidden by
wsl.exe and listening on 127.0.0.1 (WSL forwards it to Windows' localhost); or, with the sim built on Windows itself
(ssbm.sim.native: SSBM_SIM_NATIVE=1, or built there and not in WSL), as a hidden Windows process. Addresses are Dolphin's: fighter_ptrs()
returns synthetic GC addresses that the worker maps onto the sim's native structs (ssbm.sim.memory), so callers
(the Applier, EnginePool, follow-up search, clips) do not change. What differs from Dolphin:
  - no picture: video, textures, capture and frame dumps do nothing (render clips on Dolphin);
  - no human ports (no controller), no replay re-simulation (resim);
  - gameplay codes: the sim's own Slippi/UCF behaviour (UCF dashback, shield drop 0.84 + extended, SDI), the
    counterpart of our default "ucf,green,vsync" Gecko codes (green is cosmetic; vsync is timing the sim has by
    construction: one logic frame per step); "none"/"slippi" are refused;
  - savestate files are the sim's (a Dolphin .sav cannot be loaded, and the other way round);
  - services (ssbm.engine.services) are built in.
`python -m ssbm.sim check` replays scenarios on both backends and compares every frame.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import time
import zlib
from pathlib import Path

from ..config import DATA, REPO
from . import layout as L
from .felk import Engine, EngineError, bind_to_this_process
from .gecko import MatchSpec

DEFAULT_BACKEND = "sim"              # proven: python -m ssbm.sim check (docs/SIM.md), 2026-10-11
BACKENDS = ("sim", "dolphin")
DISTRO = os.environ.get("SSBM_WSL_DISTRO", "Ubuntu-24.04")
WORKER_WSL = "/mnt/" + str(REPO / "ssbm" / "sim" / "worker.py").replace("\\", "/").replace(":", "", 1)
WORKER_WSL = WORKER_WSL[:5] + WORKER_WSL[5].lower() + WORKER_WSL[6:]
CREATE_NO_WINDOW = 0x08000000
LOGS = DATA / "engine" / "sim"


def _sparse(pad: dict | None) -> dict:
    """A pad without its neutral entries (False buttons, 0.0 sticks and triggers); the worker fills them in."""
    return {k: v for k, v in (pad or {}).items() if v}


def _sparse_steps(prog: list[dict]) -> list[dict]:
    return [{**s, "pad": _sparse(s.get("pad")), **({"pads": [_sparse(x) for x in s["pads"]]} if "pads" in s else {})}
            for s in prog]


BINARY_TRACES = os.environ.get("SSBM_SIM_BINTRACE", "1") != "0"
# switches the worker reads itself (in WSL): forwarded through WSLENV when set on Windows
WORKER_ENV = ("SSBM_SIM_VERIFY", "SSBM_SIM_STRETCH", "SSBM_SIM_LIB")


def unpack_trace(b: dict) -> list[list]:
    """The rows of a worker's binary trace (ssbm.sim.worker.pack_trace): the same values JSON would give."""
    import struct
    k = len(b["fmt"])
    vals = struct.unpack("<" + b["fmt"] * b["n"], zlib.decompress(base64.b64decode(b["data"])))
    return [list(vals[i:i + k]) for i in range(0, len(vals), k)]


def backend_default() -> str:
    """SSBM_ENGINE, else DEFAULT_BACKEND; Dolphin instead of the sim in a checkout where the sim is not built yet
    (ssbm.doctor.sim_built), so a setup with Dolphin alone runs without any switch."""
    b = os.environ.get("SSBM_ENGINE")
    if not b:
        from ..doctor import sim_built
        from ..sim import native               # the sim built on Windows itself counts as built (no WSL needed)
        b = DEFAULT_BACKEND if DEFAULT_BACKEND != "sim" or sim_built() or native.built() else "dolphin"
    if b not in BACKENDS:
        raise EngineError(f"SSBM_ENGINE={b!r}: one of {BACKENDS}")
    return b


def backend_label(backend: str | None = None) -> str:
    """What a measurement ran on, for the "engine" field of a stored result (backend: as launch_engine takes it)."""
    b = backend or backend_default()
    if b == "sim":      # the sim has one code set, whatever SSBM_CODES says (SimEngine.launch refuses what it cannot run)
        return "melee-sim-light (sim), NTSC 1.02, codes ucf (built into the sim)"
    from . import codes
    return f"Felk scripting Dolphin ({b}), NTSC 1.02, codes {codes.DEFAULT}"


def launch_engine(spec: MatchSpec, backend: str | None = None, **kw) -> Engine:
    """An engine of either backend, with Engine.launch's keyword arguments."""
    backend = backend or backend_default()
    if backend == "sim":
        return SimEngine.launch(spec, **kw)
    return Engine.launch(spec, **kw)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class SimEngine(Engine):
    backend = "sim"

    @classmethod
    def launch(cls, spec: MatchSpec, name: str = "w0", timeout: float = 90.0, human_ports: tuple = (),
               capture_dir=None, dump_frames: bool = False, codes: str | None = None, **_ignored) -> "SimEngine":
        """Dolphin-only options that change nothing in a headless simulation (speed, video, visible, textures,
        draw, keep_jit, dolphin_dir, patches, services) are accepted and ignored; ones that would change what a
        caller gets raise."""
        if human_ports:
            raise EngineError("the sim engine has no controller ports for a human (use backend='dolphin')")
        if capture_dir or dump_frames:
            raise EngineError("the sim engine draws nothing: capture clips on a Dolphin engine")
        if codes is not None and set(codes.split(",")) - {"ucf", "green", "vsync"} or codes is not None and "ucf" not in codes:
            raise EngineError(f"codes={codes!r}: the sim runs Slippi's UCF behaviour only (see ssbm.engine.sim)")
        env_codes = os.environ.get("SSBM_CODES")
        if codes is None and env_codes is not None and {k.strip() for k in env_codes.split(",")} - {"ucf", "green", "vsync"}:
            # SSBM_CODES=none (vanilla) or slippi used to be ignored here, and the result labelled "codes none". A set
            # of ucf / green / vsync runs: without "ucf" it only means no replay to read Dolphin's UCF codes from
            raise EngineError(f"SSBM_CODES={env_codes}: the sim always runs Slippi's UCF behaviour; for vanilla 1.02 "
                              "or the whole Slippi code list use SSBM_ENGINE=dolphin")
        if spec.raw is not None:
            raise EngineError("the sim engine starts matches from a MatchSpec's slots, not a raw StartMelee block")
        players = [(i, s) for i, s in enumerate(spec.slots) if s is not None]
        if [i for i, _ in players] != list(range(len(players))):
            raise EngineError("the sim engine needs players in consecutive ports from P1")
        chars = ",".join(s.code for _, s in players)
        costumes = ",".join(str(s.color) for _, s in players)
        sym = L.symbols()
        symbols = json.dumps({"player_slots": sym["player_slots"].address, "seed": sym["seed"].address})
        LOGS.mkdir(parents=True, exist_ok=True)
        # one log per process and engine: several searches at once used to share search0.log ... and overwrite
        # each other's (2026-11-10: a dead worker's log was gone); logs older than two days are cleared here
        logname = f"{name}-p{os.getpid()}.log"
        for old_log in LOGS.glob("*.log"):
            try:
                if time.time() - old_log.stat().st_mtime > 2 * 86400:
                    old_log.unlink()
            except OSError:
                pass
        log = open(LOGS / logname, "w", encoding="utf-8")
        port = _free_port()
        # SSBM_SIM_ROWS=0: trace rows read one op at a time (the worker's --rows); SSBM_SIM_ROWCHECK=1: both ways,
        # compared on every row
        args = ["wsl.exe", "-d", DISTRO, "--", "python3", WORKER_WSL, "--port", str(port), "--chars", chars,
                "--stage", spec.stage, "--costumes", costumes, "--symbols", symbols,
                "--rows", os.environ.get("SSBM_SIM_ROWS", "1")] + (["--rowcheck"] if os.environ.get("SSBM_SIM_ROWCHECK") == "1" else [])             + (["--record", os.environ["SSBM_SIM_RECORD"]] if os.environ.get("SSBM_SIM_RECORD") else [])
        from ..sim import native
        if os.name != "nt":                      # the search itself runs in WSL / Linux: start the worker directly
            args = [os.environ.get("SSBM_SIM_PYTHON", "python3"), str(REPO / "ssbm" / "sim" / "worker.py")] + args[6:]
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        elif native.enabled():                   # the sim built on Windows itself (ssbm.sim.native): a Windows process,
            # no wsl.exe; the same worker with its library, game data and layout map named in its environment
            args = native.worker_command() + args[6:]
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=CREATE_NO_WINDOW, env=dict(os.environ, **native.worker_env()))
        else:
            # the worker's own switches, read inside WSL: wsl.exe passes no Windows environment unless WSLENV names
            # it (2026-11-10: SSBM_SIM_VERIFY=1 set on Windows never reached the workers)
            env = dict(os.environ)
            env["WSLENV"] = ":".join(x for x in [env.get("WSLENV", "")] + [k for k in WORKER_ENV if env.get(k)] if x)
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    creationflags=CREATE_NO_WINDOW, env=env)
        bind_to_this_process(proc.pid)
        deadline = time.time() + timeout
        conn = None
        try:
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise EngineError(f"sim worker exited ({proc.returncode}): see {LOGS / logname}")
                try:
                    # short tries: on Windows a connect to a port nobody listens on yet blocks for its whole timeout,
                    # and 2 s of that (plus the sleep) added about 0.4 s to every sim launch
                    conn = socket.create_connection(("127.0.0.1", port), timeout=0.25)
                    break
                except OSError:
                    time.sleep(0.05)
            if conn is None:
                raise EngineError(f"sim worker did not listen within {timeout}s (see {LOGS / logname})")
        except BaseException:                    # timed out, exited or interrupted while waiting: not left running
            if proc.poll() is None:
                proc.kill()
            log.close()
            raise
        conn.settimeout(None)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            eng = cls(proc, conn, LOGS)          # ends the worker itself when its hello fails
        except BaseException:
            log.close()
            raise
        eng._log = log
        eng._log_path = LOGS / logname
        return eng

    def close(self) -> None:
        super().close()
        log = getattr(self, "_log", None)
        if log:
            log.close()

    def load(self, slot: str) -> dict:
        """Deferred: sent with the next run (one relay round trip less per branch), or before any other call."""
        self._pending_load = slot
        return {}

    def call(self, op: str, timeout: float | None = 60.0, **kw) -> dict:
        pending = getattr(self, "_pending_load", None)
        if pending is not None and op != "run":
            self._pending_load = None
            super().call("load", slot=pending)
        try:
            return super().call(op, timeout, **kw)
        except EngineError as e:
            path = getattr(self, "_log_path", None)
            if path is None or "closed the connection" not in str(e):
                raise
            try:
                tail = Path(path).read_text(encoding="utf-8", errors="replace")[-1500:]
            except OSError:
                tail = "(log unreadable)"
            raise EngineError(f"{e}; worker exit {self.proc.poll()}, log {path}:\n{tail}") from None

    def save_file(self, path: str | Path) -> dict:
        return self.call("savefile", path=str(Path(path).resolve()), timeout=120)

    def run(self, inputs: list[dict], trace: list | None = None, every: int = 1,
            timeout: float | None = 600.0, steps: dict | None = None, n: int | None = None,
            react: dict | None = None, stop: list | None = None, stop_after: int = 0,
            idle: dict | None = None, fork: dict | None = None) -> list[list]:
        """Engine.run's contract, sent compactly: WSL's localhost relay moves only ~1.5 MB/s, so pads go as their
        non-neutral keys only and repeated frames run-length encoded ("inputs_rle": [[count, frame], ...])."""
        n = len(inputs) if n is None else n
        frames = [{str(p): _sparse(v) for p, v in fr.items()} for fr in inputs]
        rle: list = []
        for fr in frames:
            if rle and rle[-1][1] == fr:
                rle[-1][0] += 1
            else:
                rle.append([1, fr])
        st = {str(p): _sparse_steps(prog) for p, prog in (steps or {}).items()}
        rc = {str(p): {**x, "pads": [_sparse(y) for y in x["pads"]], **({"last": _sparse(x["last"])} if x.get("last") else {})}
              for p, x in (react or {}).items()}
        fk = None
        if fork:
            # a probe's steps go as a port's steps do, so the worker's fork check compares like with like
            fk = {k: ([{**p, "port": str(p["port"]), "steps": _sparse_steps(p["steps"])} for p in v] if k == "probe" else v)
                  for k, v in fork.items()}
        pending, self._pending_load = getattr(self, "_pending_load", None), None
        # next_seeds: a one-shot schedule of RNG seeds, one per frame (set by ssbm.sim.check --sync-rng)
        seeds, self.next_seeds = getattr(self, "next_seeds", None), None
        r = self.call("run", z=True, zb=BINARY_TRACES, load=pending, inputs_rle=rle, seeds=seeds, trace=[list(x) for x in (trace or [])], every=every, timeout=timeout,
                      steps=st or None, n=n, react=rc or None, stop=stop or None, stop_after=stop_after,
                      idle={str(p): c for p, c in idle.items()} if idle else None, fork=fk)
        self.last_steps = r.get("steps")
        self.last_react = r.get("react")
        self.last_fork = r.get("fork")
        self.last_torn = []
        if "trace_b" in r:
            return unpack_trace(r["trace_b"])
        if "trace_z" in r:
            return json.loads(zlib.decompress(base64.b64decode(r["trace_z"])))
        return r["trace"]

    def wait_for_match(self, settle_frames: int = 0, timeout: float = 120.0) -> list[int]:
        """As Engine's: the first frame both fighters are in Wait (the sim starts in the match, before GO)."""
        fps = self.fighter_ptrs()
        self.until([(fp + L.fighter_offset("motion_id"), "eq", 14) for fp in fps[:2]], max_frames=600, timeout=timeout)
        self.exact_start = True
        if settle_frames:
            self.run([{}] * settle_frames)
        return fps
