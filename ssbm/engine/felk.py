"""Drive the real game in Felk's scripting Dolphin (preview4, upstream 2412 + Python API).

    from ssbm.engine.felk import Engine
    from ssbm.engine.gecko import MatchSpec, Slot
    with Engine.launch(MatchSpec("GrNBa.dat", [Slot("Sk"), Slot("Fx", color=1)])) as eng:
        eng.wait_for_match()
        eng.save("root")
        trace = eng.run(inputs=[{0: {"B": True}}] + [{}] * 30, trace=eng.fighter_trace_ops())

Each instance gets its own user directory under data/engine/users/<name> (config,
GameSettings/GALE01.ini with Boot To Match + Match Setup), runs the in-emulator worker
(felk_worker.py) and connects back to us on 127.0.0.1. Determinism settings follow
Slippi playback (single-core, GPU determinism fake-completion). Windows are shown
minimized without activation unless visible=True.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
from functools import lru_cache
import os
import socket
import subprocess
import threading
import time
import weakref
from pathlib import Path

from ..config import DATA, EXTERNAL, iso_path
from . import layout as L
from .gecko import MatchSpec, game_ini

DOLPHIN_DIR = EXTERNAL / "dolphin-scripting"
DOLPHIN_EXE = DOLPHIN_DIR / "Dolphin.exe"
# Opt-in faster engine: an own build of the same Felk commit with a patch
# (scripts/engine/keep_jit_on_load.patch, where present) that keeps Dolphin's JIT block
# cache across savestate loads (DOLPHIN_KEEP_JIT_ON_LOAD=1) instead of recompiling every run.
# SSBM_DOLPHIN_DIR picks the engine folder, SSBM_KEEP_JIT=1 turns the keep on; both off by default.
# The stock build ignores DOLPHIN_KEEP_JIT_ON_LOAD.
FAST_DOLPHIN_DIR = EXTERNAL / "dolphin-scripting-fast"


def resolve_dolphin_dir(override: str | Path | None = None) -> Path:
    d = override or os.environ.get("SSBM_DOLPHIN_DIR")
    if not d:
        return DOLPHIN_DIR
    p = Path(d)
    return p if p.is_absolute() else (EXTERNAL.parent / p).resolve()


def keep_jit_default() -> bool:
    return os.environ.get("SSBM_KEEP_JIT", "") not in ("", "0")


WORKER = Path(__file__).with_name("felk_worker.py")
WORKER_CORE = Path(__file__).with_name("worker_core.py")


def worker_script(user: Path) -> Path:
    """felk_worker.py with ssbm/engine/worker_core.py embedded as the module W (Felk runs one script file), written
    into the engine's user dir: the plan logic exists once, shared with the sim worker."""
    core = WORKER_CORE.read_text(encoding="utf-8")
    head = ("import types as _types\n"
            f"W = _types.ModuleType('worker_core')\nexec(compile({core!r}, 'worker_core.py', 'exec'), W.__dict__)\n")
    out = user / "worker.py"
    out.write_text(head + WORKER.read_text(encoding="utf-8"), encoding="utf-8")
    return out
USERS = DATA / "engine" / "users"

PAD_NEUTRAL = {"A": False, "B": False, "X": False, "Y": False, "Z": False, "Start": False,
               "Up": False, "Down": False, "Left": False, "Right": False, "L": False, "R": False,
               "StickX": 0.0, "StickY": 0.0, "CStickX": 0.0, "CStickY": 0.0,
               "TriggerLeft": 0.0, "TriggerRight": 0.0}


def full_pad(partial: dict | None) -> dict:
    """Every key set, so nothing leaks from a previous frame or a host device."""
    d = dict(PAD_NEUTRAL)
    if partial:
        d.update(partial)
    return d


def dolphin_ini(speed: float, video: str, dump_frames: bool = False, human_ports: tuple = (), pad_ports: int = 2) -> str:
    # dump_frames: every rendered frame is written as a PNG to <user>/Dump/Frames (with
    # gfx_ini's DumpFramesAsImages), for GIFs of engine runs (scripts/capture_gif.py)
    # human_ports: SI ports bound to a real controller through the GameCube Adapter for Wii U
    # (SIDevice 12; adapter port N drives SI port N), for live practice with a real controller
    # pad_ports: SI ports with a standard controller plugged in (SIDevice 6) for scripted input; the match's slot
    # count when it has more than two (an unplugged port reads zeros: the padhook check caught it, 2026-12-03)
    movie = "[Movie]\nDumpFrames = True\nDumpFramesSilent = True\n" if dump_frames else ""
    # SSBM_DUMP_AUDIO=1: the game's sound from boot to close in <user>/Dump/Audio/dspdump.wav (emulated time, so
    # unaffected by EmulationSpeed); felk_worker's capture logs each picture's VI count to place it in that track
    audio = "DumpAudio = True\nDumpAudioSilent = True\n" if os.environ.get("SSBM_DUMP_AUDIO") == "1" else ""
    # Emulated CPU at 2x (SSBM_OVERCLOCK=0 for 1x): at 1x the game's logic for some frames (a grab, a throw release, a
    # hit on Fox or Falco) was still running at the VI where the worker reads, so that trace row was half-updated
    # (anim frame -1, percent risen with hitlag still 0) and the next VI ran two logic frames. With headroom every
    # VI runs exactly one complete logic frame: 15/15 melee-sim-light scenarios bit-exact (2026-10-10), none before
    # on Fox/Falco grabs. Game outcomes did not differ, only what a row showed; felk_worker's "torn" check guards it.
    oc = float(os.environ.get("SSBM_OVERCLOCK") or 2.0)
    overclock = f"OverclockEnable = True\nOverclock = {oc:.4f}\n" if oc and oc != 1.0 else ""
    return movie + f"""[Analytics]
Enabled = False
PermissionAsked = True
[AutoUpdate]
UpdateTrack =
[Core]
CPUThread = False
EnableCustomRTC = True
CustomRTCValue = 0x386D4380
{overclock}EnableCheats = True
GPUDeterminismMode = fake-completion
EmulationSpeed = {speed:.8f}
GFXBackend = {video}
""" + "".join(f"SIDevice{i} = {12 if i in human_ports else (6 if i < max(2, pad_ports) else 0)}\n" for i in range(4)) + """[DSP]
Backend = No Audio Output
""" + audio + """[Display]
RenderToMain = True
Fullscreen = False
[Interface]
ConfirmStop = False
UsePanicHandlers = False
OnScreenDisplayMessages = True
"""


@lru_cache(maxsize=1)
def no_draw_patches() -> list[tuple[int, bytes]]:
    """A nop over the scene loop's call to the GObj draw pass (gm_801A4D34 -> HSD_GObj_80390FC0), found by scanning
    the DOL. Without drawing, the game's frame work fits inside one VI, so the worker never reads a frame whose logic
    is still running (see dolphin_ini)."""
    from ..dol import Dol
    from ..iso import open_default
    syms = L.symbols()
    f, target = syms["gm_801A4D34"], syms["HSD_GObj_80390FC0"].address
    with open_default() as d:
        dol = Dol(d.dol())
    found = []
    for a in range(f.address, f.address + f.size, 4):
        w = dol.u32(a)
        if w >> 26 == 18 and w & 3 == 1:          # bl
            off = w & 0x3FFFFFC
            off -= 0x4000000 if off & 0x2000000 else 0
            if a + off == target:
                found.append(a)
    if len(found) != 1:
        raise EngineError(f"expected one call to the draw pass in gm_801A4D34, found {len(found)}")
    return [(found[0], bytes.fromhex("60000000"))]


def gcpad_ini() -> str:
    # ports exist as Standard Controllers but are bound to no host device: only the
    # script's per-frame override drives them
    return "".join(f"[GCPad{i}]\nDevice = None/0/None\n" for i in range(1, 5))


def gfx_ini(dump_frames: bool, internal_res: int = 1, hires: bool = False) -> str:
    # SkipDuplicateXFBs off: the game re-presents some frames (the dump lost 7-8 of 78 with it on);
    # internal_res: the rendering scale (2 = 1280x1056), for sharper captured pictures;
    # hires: load the custom textures in <user>/Load/Textures/GALE01 (see prepare_user_dir's textures)
    res = f"InternalResolution = {int(internal_res)}\n" if internal_res != 1 else ""
    res += "HiresTextures = True\n" if hires else ""
    return ("[Settings]\n" + res + ("DumpFramesAsImages = True\nInternalResolutionFrameDumps = True\nPNGCompressionLevel = 1\n"
                                    "[Hacks]\nSkipDuplicateXFBs = False\n" if dump_frames else ""))


# ---- one live engine per user dir ------------------------------------------------------------
# Dolphin reads the user dir's INIs while it boots, and GameSettings/GALE01.ini holds the match spec
# (stage and characters), so two engines launched under one name, by two processes or two sessions,
# can boot each other's match (on 2026-10-06 a four-engine pool traced Fox's physics for a Falcon
# spec, most likely while another pool held the same search0-3 names; not proven). Engine.launch claims
# the name with an exclusive lock on <name>.lock beside the dir; a name another live engine holds
# gets a numbered suffix (search0 -> search0-1). close() releases the claim, and the OS releases it
# when the process ends, however it ends.
def claim_user_dir(name: str):
    """(name actually claimed, the open lock file to keep until the engine closes)."""
    import msvcrt
    USERS.mkdir(parents=True, exist_ok=True)
    for k in range(100):
        cand = name if k == 0 else f"{name}-{k}"
        f = open(USERS / f"{cand}.lock", "a+b")
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return cand, f
        except OSError:
            f.close()
    raise EngineError(f"no free engine user dir for {name!r} (100 claimed)")


def release_user_dir(f) -> None:
    import msvcrt
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    f.close()


def prepare_user_dir(name: str, spec: MatchSpec, speed: float = 1.0, video: str = "D3D11",
                     dump_frames: bool = False, internal_res: int = 1, human_ports: tuple = (),
                     textures: str | Path | None = None) -> Path:
    """textures: a folder of Dolphin custom textures (tex1_*.png) copied into this user dir's
    Load/Textures/GALE01, with custom textures switched on; None leaves any earlier copy unused."""
    u = USERS / name
    (u / "Config").mkdir(parents=True, exist_ok=True)
    (u / "GameSettings").mkdir(parents=True, exist_ok=True)
    pads = sum(1 for sl in spec.slots if sl is not None) if spec.raw is None else 2
    (u / "Config" / "Dolphin.ini").write_text(dolphin_ini(speed, video, dump_frames, tuple(human_ports), pads),
                                              encoding="utf-8")
    if textures:
        import shutil
        dest = u / "Load" / "Textures" / "GALE01"
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(textures, dest)
    (u / "Config" / "GFX.ini").write_text(gfx_ini(dump_frames, internal_res, hires=bool(textures)), encoding="utf-8")
    (u / "Config" / "GCPadNew.ini").write_text(gcpad_ini(), encoding="utf-8")
    (u / "GameSettings" / "GALE01.ini").write_text(game_ini(spec), encoding="utf-8")
    return u


# ---- window handling (no keystrokes, no focus changes) -------------------------------
# ---- engine lifetime: Dolphin dies with the Python process that launched it ------------------
# A killed or crashed controller used to leave Dolphin running at full speed with nobody driving
# it. Every engine is put in one job object with KILL_ON_JOB_CLOSE: when this process ends, by
# any means, the OS closes the job handle and terminates its processes.
class _NoDLL:
    """Off Windows (the search run inside WSL drives sim engines only): a stand-in for a WinDLL whose functions
    accept their restype / argtypes and return 0, so the job object and window helpers do nothing."""
    class _Fn:
        def __call__(self, *a, **k):
            return 0

    def __getattr__(self, name):
        fn = self._Fn()
        object.__setattr__(self, name, fn)
        return fn


_WIN = os.name == "nt"
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if _WIN else _NoDLL()
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JobObjectExtendedLimitInformation = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_kernel32.CreateJobObjectW.restype = wt.HANDLE
_kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
_kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
_kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_JOB = None


def _engine_job():
    global _JOB
    if _JOB is None:
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _kernel32.SetInformationJobObject(job, _JobObjectExtendedLimitInformation, ctypes.byref(info),
                                                 ctypes.sizeof(info)):
            _kernel32.CloseHandle(job)
            return None
        _JOB = job                      # never closed: it lives as long as this process
    return _JOB


def bind_to_this_process(pid: int) -> bool:
    """Put a child process in the engine job, so it is terminated when this process ends."""
    job = _engine_job()
    if not job:
        return False
    h = _kernel32.OpenProcess(0x0001 | 0x0100, False, pid)   # PROCESS_TERMINATE | PROCESS_SET_QUOTA
    if not h:
        return False
    try:
        return bool(_kernel32.AssignProcessToJobObject(job, h))
    finally:
        _kernel32.CloseHandle(h)


_user32 = ctypes.WinDLL("user32", use_last_error=True) if _WIN else _NoDLL()
_EnumWindowsProc = (ctypes.WINFUNCTYPE if _WIN else ctypes.CFUNCTYPE)(wt.BOOL, wt.HWND, wt.LPARAM)
SW_SHOWMINNOACTIVE = 7


def windows_of(pid: int) -> list[int]:
    out: list[int] = []

    def cb(hwnd, _lp):
        p = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and _user32.IsWindowVisible(hwnd):
            out.append(hwnd)
        return True

    _user32.EnumWindows(_EnumWindowsProc(cb), 0)
    return out


SW_HIDE = 0


def keep_hidden(proc: subprocess.Popen) -> None:
    """Hide the process's windows for as long as it runs: no taskbar entry, no focus change.
    Dolphin creates its render window well after start-up (the 20-second minimize watch in
    keep_minimized missed it, and the windows piled up on the taskbar).
    Hidden engines keep running; the Null backend draws nothing anyway."""
    pid = proc.pid

    def run():
        while proc.poll() is None:
            for h in windows_of(pid):
                if _user32.IsWindowVisible(h):
                    _user32.ShowWindow(h, SW_HIDE)
            time.sleep(0.05)
    threading.Thread(target=run, daemon=True).start()


def keep_minimized(pid: int, seconds: float = 20.0) -> None:
    """Minimize the process's windows without activating them while it starts up."""
    def run():
        end = time.time() + seconds
        while time.time() < end:
            for h in windows_of(pid):
                if not _user32.IsIconic(h):
                    _user32.ShowWindow(h, SW_SHOWMINNOACTIVE)
            time.sleep(0.05)
    threading.Thread(target=run, daemon=True).start()


class EngineError(RuntimeError):
    pass


def _full_steps(prog: list[dict]) -> list[dict]:
    return [{**s, "pad": full_pad(s.get("pad")), **({"pads": [full_pad(x) for x in s["pads"]]} if "pads" in s else {})}
            for s in prog]


LIVE: "weakref.WeakSet[Engine]" = weakref.WeakSet()   # every engine object of this process that is not closed yet


def abort_all() -> int:
    """Engine.abort on every open engine of this process (a caller stopping work that is in flight on other threads).
    Returns how many were open."""
    engines = list(LIVE)
    for e in engines:
        e.abort()
    return len(engines)


class Engine:
    backend = "dolphin"              # ssbm.engine.sim.SimEngine: "sim"

    def __init__(self, proc: subprocess.Popen, conn: socket.socket, user_dir: Path):
        LIVE.add(self)
        self.proc = proc
        self.conn = conn
        self.user_dir = user_dir
        self.human_ports: frozenset = frozenset()
        self._buf = b""
        self._id = 0
        self.last_torn: list[int] = []   # run rows read while that frame's game logic was still running
        self.torn_rows = 0
        self.last_fork: dict | None = None   # the last run's fork probes (run(fork=...))
        try:
            self.hello = self._recv()
        except BaseException:
            # no engine is returned, so no caller can close it: the process is ended here (it used to run on, at full
            # speed, until this process exited)
            self.abort()
            try:
                conn.close()
            except OSError:
                pass
            LIVE.discard(self)
            raise

    # ---- lifecycle ------------------------------------------------------------
    @classmethod
    def launch(cls, spec: MatchSpec, name: str = "w0", speed: float = 1.0, video: str = "D3D11",
               visible: bool = False, batch: bool = True, timeout: float = 90.0,
               patches: list[tuple[int, bytes]] | None = None, services: bool = False,
               dump_frames: bool = False, capture_dir: str | Path | None = None,
               internal_res: int = 1, human_ports: tuple = (),
               textures: str | Path | None = None, codes: str | None = None,
               dolphin_dir: str | Path | None = None, keep_jit: bool | None = None,
               draw: bool | None = None) -> "Engine":
        """patches: (address, bytes) written into RAM by the worker at the first frame, before
        any match code runs (code hooks in unused regions, see ssbm.replay.resim). services adds
        ssbm.engine.services (game-side state changes on request). human_ports: ports played on
        a real controller through the Wii U adapter; run() never writes their pads (the adapter
        is exclusive: close Slippi first). textures: a Dolphin custom texture folder to load
        (e.g. data/texture_packs/<name>). codes: gameplay codes (ssbm.engine.codes): None
        takes the default, "ucf,green,vsync" unless SSBM_CODES says otherwise; "slippi" the whole online
        list; "none" vanilla. Replay re-simulation passes "none" and applies the replay's own.
        dolphin_dir: the engine folder (default SSBM_DOLPHIN_DIR, else external/dolphin-scripting;
        FAST_DOLPHIN_DIR is the patched build). keep_jit (default SSBM_KEEP_JIT): keep the JIT
        cache across savestate loads, which only the patched build honours. draw=False (default: SSBM_NO_DRAW=1
        turns it off) skips the game's scene drawing (no_draw_patches): nothing is rendered, the logic is unchanged."""
        from . import codes as _codes
        patches = list(patches or []) + _codes.patches(_codes.DEFAULT if codes is None else codes)
        if services:
            from .services import build
            patches = list(patches or []) + build()
        if os.environ.get("SSBM_PADHOOK") != "0":
            # scripted inputs delivered inside the logic frame (ssbm.engine.padhook: the controller polls drift
            # past the frame callback, and a run would otherwise slip a frame partway through)
            from . import padhook
            patches = list(patches) + padhook.build()
        if draw is None:
            draw = os.environ.get("SSBM_NO_DRAW") != "1"
        if not draw:
            patches = list(patches) + no_draw_patches()
        ddir = resolve_dolphin_dir(dolphin_dir)
        if not (ddir / "Dolphin.exe").exists():
            raise EngineError(f"{ddir / 'Dolphin.exe'} missing: run python -m ssbm.doctor setup --dolphin (Felk scripting-preview4)")
        keep = keep_jit_default() if keep_jit is None else bool(keep_jit)
        name, claim = claim_user_dir(name)
        try:
            eng = cls._launch(spec, name, speed, video, visible, batch, timeout, patches, dump_frames, capture_dir,
                              internal_res, human_ports, textures, ddir, keep)
        except BaseException:
            release_user_dir(claim)
            raise
        eng._claim = claim
        return eng

    @classmethod
    def _launch(cls, spec, name, speed, video, visible, batch, timeout, patches, dump_frames, capture_dir,
                internal_res, human_ports, textures, ddir: Path = DOLPHIN_DIR, keep_jit: bool = False) -> "Engine":
        user = prepare_user_dir(name, spec, speed, video, dump_frames, internal_res, tuple(human_ports), textures)
        patch_file = user / "patches.json"
        patch_file.write_text(json.dumps([[a, b.hex()] for a, b in (patches or [])]), encoding="utf-8")
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(timeout)
        port = srv.getsockname()[1]
        args = [str(ddir / "Dolphin.exe")] + (["-b"] if batch else []) + [
            "-u", str(user), "--no-python-subinterpreters", "--script", str(worker_script(user)), "-e", str(iso_path())]
        if video == "Null":
            args += ["-v", "Null"]
        si = subprocess.STARTUPINFO()
        if not visible:
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = SW_HIDE
        env = dict(os.environ, SSBM_WORKER_PORT=str(port), SSBM_WORKER_PATCHES=str(patch_file),
                   SSBM_LOGIC_CLOCK=str(L.symbols()["gm_80479D58"].address))   # +0: logic frames run (gm_801A4D34)
        from . import padhook
        env["SSBM_PADHOOK"] = str(padhook.BLOCK) if any(a == padhook.BLOCK for a, _ in (patches or [])) else "0"
        env.pop("DOLPHIN_KEEP_JIT_ON_LOAD", None)    # only from keep_jit, never inherited by accident
        if keep_jit:
            env["DOLPHIN_KEEP_JIT_ON_LOAD"] = "1"
        if capture_dir:                           # felk_worker "capture": frames drawn, per run frame
            env["SSBM_CAPTURE_DIR"] = str(capture_dir)
        with open(user / "dolphin.log", "w", encoding="utf-8") as log:      # the child keeps its own handle
            proc = subprocess.Popen(args, cwd=str(ddir), env=env, startupinfo=si,
                                    stdout=log, stderr=subprocess.STDOUT)
        bind_to_this_process(proc.pid)
        if not visible:
            keep_hidden(proc)
        deadline = time.time() + timeout
        srv.settimeout(0.5)
        try:
            while True:
                try:
                    conn, _ = srv.accept()
                    break
                except socket.timeout:
                    if proc.poll() is not None:     # it stopped at start (a missing DLL, a bad image): not waited out
                        raise EngineError(f"Dolphin exited (code {proc.returncode}) before its worker connected "
                                          f"(see {user / 'dolphin.log'})") from None
                    if time.time() > deadline:
                        raise EngineError(f"worker did not connect within {timeout}s (see {user / 'dolphin.log'})") from None
        except BaseException:                    # timed out, or interrupted while waiting: not left running
            if proc.poll() is None:
                proc.kill()
            raise
        finally:
            srv.close()
        conn.settimeout(None)
        eng = cls(proc, conn, user)
        eng.human_ports = frozenset(human_ports)
        return eng

    def close(self) -> None:
        try:
            self.call("bye", timeout=2)
        except Exception:
            pass
        try:
            self.conn.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        claim, self._claim = getattr(self, "_claim", None), None
        if claim is not None:
            release_user_dir(claim)
        LIVE.discard(self)

    def abort(self) -> None:
        """Stop this engine from another thread while a call may be waiting on it: the connection is shut down, so
        the waiting call raises (EngineError or OSError) instead of blocking, and the process is ended. Nothing is
        read or written on the connection here, so it cannot mix with the call in flight. The owner still calls
        close(), which then finds everything gone and only releases the user directory."""
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            if self.proc.poll() is None:
                self.proc.kill()
        except OSError:
            pass

    def __enter__(self) -> "Engine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- protocol -------------------------------------------------------------
    def _recv(self, timeout: float | None = 60.0) -> dict:
        self.conn.settimeout(timeout)
        while b"\n" not in self._buf:
            chunk = self.conn.recv(1 << 20)
            if not chunk:
                raise EngineError("worker closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)

    def call(self, op: str, timeout: float | None = 60.0, **kw) -> dict:
        self._id += 1
        rid = self._id
        self.conn.sendall((json.dumps({"op": op, "id": rid, **kw}) + "\n").encode())
        while True:
            msg = self._recv(timeout)
            if msg.get("id") == rid:
                if "error" in msg:
                    raise EngineError(msg["error"] + ("\n" + msg.get("tb", "") if msg.get("tb") else ""))
                return msg

    # ---- primitives -----------------------------------------------------------
    def mem(self, reads=(), writes=()) -> list:
        return self.call("mem", r=[list(x) for x in reads], w=[list(x) for x in writes])["r"]

    def bytes(self, reads=(), writes=()) -> list[bytes]:
        """reads: [(addr, n)], writes: [(addr, bytes)] -> the read bytes, writes applied first."""
        r = self.call("bytes", r=[list(x) for x in reads], w=[[a, b.hex()] for a, b in writes])["r"]
        return [bytes.fromhex(h) for h in r]

    def banner(self, lines: list[tuple[str, int]], ms: int = 3000, y: float = 1 / 3) -> None:
        """Text centred on screen with its top at fraction y of the height, for ms milliseconds (colour 0xAARRGGBB)."""
        self.call("banner", lines=[list(x) for x in lines], ms=ms, y=y)

    def osd(self, msgs: list[tuple[str, int, int]], clear: bool = False) -> None:
        """Dolphin on-screen messages: [(text, duration ms, colour 0xAARRGGBB)], newest at the bottom."""
        self.call("osd", msgs=[list(m) for m in msgs], clear=clear)

    def pause(self) -> None:
        self.call("pause")

    def resume(self) -> None:
        self.call("resume")

    def save(self, slot: str) -> dict:
        return self.call("save", slot=slot)

    def drop(self, slot: str) -> dict:
        return self.call("drop", slot=slot)

    def save_file(self, path: str | Path) -> dict:
        """Write a Dolphin savestate to disk (another engine can load it with load_file). Paths are
        made absolute: Dolphin runs in its own directory."""
        return self.call("savefile", path=str(Path(path).resolve()), timeout=120)

    def load_file(self, path: str | Path) -> dict:
        p = Path(path).resolve()
        if not p.exists():
            raise EngineError(f"no savestate at {p}")
        return self.call("loadfile", path=str(p), timeout=120)

    def until(self, conds: list[tuple[int, str, int]], max_frames: int = 1 << 20, timeout: float = 600.0) -> dict:
        """Run until every u32 condition (addr, "eq"|"ne", value) holds at a frame point, then pause."""
        return self.call("until", conds=[list(c) for c in conds], max=max_frames, timeout=timeout)

    def load(self, slot: str) -> dict:
        return self.call("load", slot=slot)

    def run(self, inputs: list[dict], trace: list | None = None, every: int = 1,
            timeout: float | None = 600.0, steps: dict | None = None, n: int | None = None,
            react: dict | None = None, stop: list | None = None, stop_after: int = 0,
            idle: dict | None = None, fork: dict | None = None) -> list[list]:
        """Advance len(inputs) (or n) frames from the current (paused) point. inputs[j] maps port
        index (0-3) to a pad dict for frame j (missing ports: neutral). steps maps a port to a
        step program (see felk_worker: pads held until frame counts or memory conditions are
        met), which then drives that port instead. Returns trace rows [j, *values] for j = 0..n
        (state at the start of each frame); with steps, self.last_steps holds the frame at which
        each step ended. react maps a port to a hit reaction (felk_worker "react": pads held or
        cycled while that port is in hitlag in a damage state); self.last_react then holds the
        frames of the hits it reacted to. stop: groups of worker conditions [type, addr, op, value];
        the run ends stop_after frames after every condition of any one group holds. idle maps a port with a step
        program to worker conditions: the run ends at the first point where that program is over and all hold (or
        to a list of such groups: any one). fork: worker_core's prefix fork, {"probe": [{"slot", "port", "steps",
        "keep"}]} (self.last_fork then holds per slot where the probe completed and whether the state is kept) or
        {"load": slot} (the run resumed from that state: no root load before it).
        self.last_torn lists rows read mid-logic (the game's logic-frame counter had not advanced; see dolphin_ini)."""
        n = len(inputs) if n is None else n
        ports = sorted(({int(p) for frame in inputs for p in frame} | {0, 1}) - self.human_ports)
        full = [{str(p): full_pad(frame.get(p) or frame.get(str(p))) for p in ports} for frame in inputs]
        full += [{str(p): full_pad(None) for p in ports}] * (n - len(full))
        st = {str(p): _full_steps(prog) for p, prog in (steps or {}).items()}
        rc = {str(p): {**x, "pads": [full_pad(y) for y in x["pads"]],
                       **({"last": full_pad(x["last"])} if x.get("last") else {})} for p, x in (react or {}).items()}
        # next_seeds: a one-shot schedule of RNG seeds, one per frame, as SimEngine has (clips: the sim's stream)
        seeds, self.next_seeds = getattr(self, "next_seeds", None), None
        extra = {"seeds": seeds, "seed_addr": L.symbols()["seed"].address} if seeds else {}
        if fork:
            extra["fork"] = {k: ([{**p, "port": str(p["port"]), "steps": _full_steps(p["steps"])} for p in v] if k == "probe" else v)
                             for k, v in fork.items()}
        r = self.call("run", inputs=full, trace=[list(x) for x in (trace or [])], every=every,
                      timeout=timeout, steps=st or None, n=n, react=rc or None, stop=stop or None,
                      stop_after=stop_after, idle={str(p): c for p, c in idle.items()} if idle else None, **extra)
        self.last_steps = r.get("steps")
        self.last_react = r.get("react")
        self.last_fork = r.get("fork")
        self.last_torn = r.get("torn", [])
        self.torn_rows += len(self.last_torn)
        # ssbm.engine.padhook's account of this run: injected per logic frame; tag_mismatch / empty: frames the hook
        # could not serve; prev: frames where Dolphin's own poll had the previous point's input (the drift, fixed by
        # the hook); other: pad_status disagrees with Dolphin's conversion (samples)
        self.last_padhook = r.get("padhook")
        ph = self.last_padhook
        # padhook_strict = False (a harness driving menus or mods): menus and mods outside the 60:60 timing, where a frame the
        # hook could not tag is harmless
        if ph and (ph["tag_mismatch"] or ph["other"]) and getattr(self, "padhook_strict", True):
            raise EngineError(f"padhook: {ph}")
        return r["trace"]

    # ---- game-level helpers -----------------------------------------------------
    def fighter_ptrs(self) -> list[int | None]:
        ents = self.mem([("u32", L.player_slot(i) + L.STATIC_PLAYER["player_entity"][0]) for i in range(4)])
        out = []
        reads = [("u32", e + L.GOBJ_USER_DATA) for e in ents if 0x80000000 <= e < 0x81800000]
        vals = iter(self.mem(reads)) if reads else iter(())
        for e in ents:
            out.append(next(vals) if 0x80000000 <= e < 0x81800000 else None)
        return out

    def wait_for_match(self, settle_frames: int = 0, timeout: float = 120.0) -> list[int]:
        """Run until P1 and P2 fighters exist and are both in a grounded Wait (14) state,
        then pause. Returns the fighter pointers."""
        t0 = time.time()
        wait_id = 14
        # Stop on an exact frame rather than wherever wall-clock polling finds the match: the worker pauses at the
        # first point both player entities exist, then at the first point both fighters are in Wait. Polled, the
        # match had run a boot-dependent 1,280-1,540 frames, and the root states differed (input timers, idle pose,
        # hurtbox positions), which changed outcomes (Puff's tumble roll after Falcon's forward or back throw at 100%, 2026-10-10).
        ents = [L.player_slot(i) + L.STATIC_PLAYER["player_entity"][0] for i in range(2)]
        if not all(self.mem([("u32", a) for a in ents])):
            self.until([(a, "ne", 0) for a in ents], timeout=timeout)
            fps = self.fighter_ptrs()
            if fps[0] and fps[1]:
                self.until([(fp + L.fighter_offset("motion_id"), "eq", wait_id) for fp in fps[:2]], max_frames=600,
                           timeout=timeout)
                ms = self.mem([("s32", fp + L.fighter_offset("motion_id")) for fp in fps[:2]])
                if all(m == wait_id for m in ms):
                    self.exact_start = True
                    if settle_frames:
                        self.run([{}] * settle_frames)
                    return fps
            self.resume()
        self.exact_start = False
        while time.time() - t0 < timeout:
            fps = self.fighter_ptrs()
            if fps[0] and fps[1]:
                ms = self.mem([("s32", fp + L.fighter_offset("motion_id")) for fp in fps[:2]])
                if all(m == wait_id for m in ms):
                    self.pause()
                    if settle_frames:
                        self.run([{}] * settle_frames)
                    return fps
            time.sleep(0.25)
        raise EngineError("match did not start (both fighters in Wait) within timeout")

    def fighter_trace_ops(self, fps: list[int | None] | None = None) -> list[tuple[str, int]]:
        fps = fps or self.fighter_ptrs()
        ops = []
        for fp in fps[:2]:
            if fp is None:
                continue
            for field, t in (("motion_id", "s32"), ("cur_anim_frame", "f32"), ("facing_dir", "f32"),
                             ("x1830_percent", "f32"), ("x195c_hitlag_frames", "f32"),
                             ("x1968_jumpsUsed", "u8"), ("shield_health", "f32"), ("ground_or_air", "s32")):
                ops.append((t, fp + L.fighter_offset(field)))
            pos = fp + L.fighter_offset("cur_pos")
            ops += [("f32", pos), ("f32", pos + 4)]
            sv = fp + L.fighter_offset("self_vel")
            ops += [("f32", sv), ("f32", sv + 4)]
        return ops


TRACE_FIELDS = ["motion_id", "anim_frame", "facing", "percent", "hitlag", "jumps_used", "shield",
                "airborne", "x", "y", "self_vx", "self_vy"]


def unpack_trace(rows: list[list], n_fighters: int = 2) -> list[dict]:
    """Rows from fighter_trace_ops -> [{"j": j, "p1": {...}, "p2": {...}}]."""
    k = len(TRACE_FIELDS)
    out = []
    for row in rows:
        d = {"j": row[0]}
        for i in range(n_fighters):
            vals = row[1 + i * k: 1 + (i + 1) * k]
            if len(vals) == k:
                d[f"p{i + 1}"] = dict(zip(TRACE_FIELDS, vals))
        out.append(d)
    return out
