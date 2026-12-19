"""Setup doctor: what this checkout can do right now, and the exact fix for every missing piece.

    python -m ssbm.doctor                      # check everything; changes nothing
    python -m ssbm.doctor setup [--iso PATH]   # the automatic steps: local.toml, the decomp clone, ground truth from the disc
    python -m ssbm.doctor setup --dolphin      # ... and download Felk's scripting Dolphin (preview4) into external/
    python -m ssbm.doctor setup --sim          # ... and build the sim on Windows itself (ssbm.sim.native: a portable
                                               # compiler and upstream's pinned source are downloaded; no WSL, no admin)
    python -m ssbm.doctor --json               # the same checks as JSON

Stages (the first is needed by all the others, which are independent of each other):
  gt        the disc image and the decomp, and the ground truth generated from them (data/gt): ssbm.iso, ssbm.gt.fighters /
            stages / common, the MCP tools states and lookup
  dolphin   Felk's scripting Dolphin: engine_scene on the real game, ssbm.gt.live (frame_data), ssbm.replay.resim
  sim       melee-sim-light, built on Windows itself (setup --sim) or in WSL (python -m ssbm.sim build): engine_scene
            at full speed (the default backend once it is built)
  replays   the replay frame cache: the MCP tools replay_sets and replay_query

Nothing here writes to the ISO or to Slippi Launcher's files. setup --iso sets iso_path in local.toml (made when there
is none; its other lines are kept), clones into external/ and generates into data/; neither folder is ever committed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config
from .config import DATA, DECOMP, EXTERNAL, REPO

PYTHON_MIN = (3, 12)
# The revisions everything here was last proven on. Names and offsets are parsed from the decomp at runtime, so a newer
# decomp can rename what the engine code asks for: setup fetches this commit, and the check says when the clone is at
# another one. Bump it together with a passing `python -m ssbm.sim check` (the sim's own pin is MSL_REV in
# scripts/simlight/build.sh).
DECOMP_URL = "https://github.com/doldecomp/melee.git"
DECOMP_REV = "e78dc8349c587ca5d2f97322834b625d3bd1abc3"
# Felk's scripting Dolphin, release "scripting-preview4" (asset name, size and digest read from the GitHub release,
# 2026-12-03). Downloaded by `setup --dolphin` on request, never redistributed with this repo.
DOLPHIN_PAGE = "https://github.com/Felk/dolphin/releases/tag/scripting-preview4"
DOLPHIN_ASSET = "dolphin-scripting-preview4-x64.7z"
DOLPHIN_URL = f"https://github.com/Felk/dolphin/releases/download/scripting-preview4/{DOLPHIN_ASSET}"
DOLPHIN_SHA256 = "fc6b298852b54aaed71c7e925919aced0b56ceca7289bfcc07c06b4f47970da0"
DECOMP_ZIP = f"https://github.com/doldecomp/melee/archive/{DECOMP_REV}.zip"      # setup without git
# 7-Zip 26.06's standalone console unpacker (asset size 600064 and digest from the GitHub release, 2026-12-03): only
# fetched when setup has to unpack Dolphin's .7z on a PC that has no 7-Zip
SEVENZR_URL = "https://github.com/ip7z/7zip/releases/download/26.06/7zr.exe"
SEVENZR_SHA256 = "e80db2dad715a6c5adabe292d31ed54e11f4e9b99ca349827b50573b175891bc"
# Microsoft's C++ runtime: Dolphin.exe (built with Visual C++ 14.34) imports msvcp140*.dll, which its archive does not
# carry; without them Windows refuses to start it. Microsoft's own installer (signed, checked before it runs) puts them
# in System32; it asks for Windows' permission once.
VC_DLLS = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll")
VC_MIN = (14, 34)
VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
WSL_TOOLS = ("gcc-13", "clang", "make", "git", "rsync", "python3")
SIM_LIB = "~/melee-sim-light/build/melee_core/python-release/libmelee_core.so"   # ssbm.sim.ffi.LIB
SIM_DATA = "~/.cache/ssbm-sim/data/raw"                                          # ssbm.sim.ffi.DATA
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

STAGES = {
    "base": "Python and this checkout",
    "gt": "Ground truth (disc + decomp): ssbm.iso, ssbm.gt.*, MCP states / lookup",
    "dolphin": "Dolphin engine: MCP engine_scene on the real game, ssbm.gt.live (MCP frame_data), ssbm.replay.resim",
    "sim": "Sim engine (optional): MCP engine_scene at full speed, the default backend once built",
    "replays": "Replays (optional): MCP replay_sets / replay_query",
}


@dataclass
class Item:
    stage: str
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""            # the exact command or edit; empty when ok
    needed: bool = True      # False: a note (its absence does not hold the stage back)


def _rel(p: Path) -> str:
    try:
        return p.relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def _run(args: list[str], timeout: float = 60, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                          stdin=subprocess.DEVNULL, **kw)       # no stdin: wsl.exe must never wait for a key


# ---- base ---------------------------------------------------------------------------------------------------------------
def _base() -> list[Item]:
    v = sys.version_info
    out = [Item("base", "Python", v[:2] >= PYTHON_MIN, f"{v.major}.{v.minor}.{v.micro}",
                "" if v[:2] >= PYTHON_MIN else f"install Python {PYTHON_MIN[0]}.{PYTHON_MIN[1]} or newer (python.org)")]
    try:
        import numpy
        out.append(Item("base", "numpy", True, numpy.__version__))
    except ImportError:
        out.append(Item("base", "numpy", False, "not installed", "pip install -e .   (or: pip install numpy)"))
    whole = (REPO / "scripts" / "simlight" / "build.sh").exists()
    out.append(Item("base", "files", whole, str(REPO),
                    "" if whole else "run from this repo's folder itself (pip install -e . keeps the package there; "
                                     "a plain pip install copies it away from scripts/, data/ and external/)"))
    return out


# ---- ground truth -------------------------------------------------------------------------------------------------------
def _iso_source() -> str:
    if os.environ.get("SSBM_ISO"):
        return "SSBM_ISO"
    if config._local_config().get("iso_path"):
        return "local.toml"
    return "Slippi Launcher's setting"


def _iso() -> Item:
    fix = 'python -m ssbm.doctor setup --iso "D:/path/to/Melee.iso"   (or set SSBM_ISO; NTSC 1.02, .iso / .gcm / .ciso)'
    try:
        p = config.iso_path()
    except FileNotFoundError:
        return Item("gt", "ISO", False, "none configured", fix)
    except Exception as e:  # noqa: BLE001 - a broken local.toml or Slippi settings file is the finding
        return Item("gt", "ISO", False, f"{type(e).__name__}: {e}", fix)
    src = _iso_source()
    if not p.is_file():
        return Item("gt", "ISO", False, f"{p} (from {src}) does not exist", fix)
    try:
        from .iso import DiscImage
        with DiscImage(p) as img:
            gid, rev = img.game_id, img.revision
    except Exception as e:  # noqa: BLE001
        return Item("gt", "ISO", False, f"{p}: not a readable disc image ({type(e).__name__}: {e})", fix)
    if (gid, rev) != ("GALE01", 2):
        return Item("gt", "ISO", False, f"{p} is {gid} revision {rev}; everything here is for GALE01 revision 2 "
                                         "(NTSC 1.02)", fix)
    return Item("gt", "ISO", True, f"{p} (GALE01 rev 2 = NTSC 1.02, from {src})")


def decomp_rev() -> str | None:
    """The decomp's commit: from its own git clone, else from the .rev file written when it was unpacked from the
    commit's archive (setup without git)."""
    mark = DECOMP / ".rev"
    if not (DECOMP / ".git").exists():
        return mark.read_text(encoding="utf-8").strip() if mark.exists() else None
    try:        # setup's own clone is checked out at the commit itself: HEAD holds it, and no git process is started
        head = (DECOMP / ".git" / "HEAD").read_text(encoding="ascii", errors="replace").strip()
        if len(head) == 40 and all(c in "0123456789abcdef" for c in head):
            return head
    except OSError:
        pass
    try:
        r = _run(["git", "-C", str(DECOMP), "rev-parse", "HEAD"], timeout=20)
        return r.stdout.decode().strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _decomp() -> list[Item]:
    if not (DECOMP / "src" / "melee" / "ft" / "types.h").exists():
        return [Item("gt", "decomp", False, f"{_rel(DECOMP)} missing",
                     f"python -m ssbm.doctor setup   (fetches {DECOMP_URL} at the tested commit {DECOMP_REV[:7]})")]
    out = [Item("gt", "decomp", True, _rel(DECOMP))]
    rev = decomp_rev()
    if rev and rev != DECOMP_REV:
        out.append(Item("gt", "decomp revision", False, f"{rev[:7]}, tested with {DECOMP_REV[:7]}: fine while "
                        "everything passes; a renamed symbol or member shows up as a parser error",
                        f"git -C {_rel(DECOMP)} fetch --depth 1 origin {DECOMP_REV} && "
                        f"git -C {_rel(DECOMP)} checkout FETCH_HEAD", needed=False))
    return out


def _generated() -> list[Item]:
    from .scenario import CAST
    out = []
    n = len(list((DATA / "gt" / "fighters").glob("*.json")))
    out.append(Item("gt", "fighters", n >= len(CAST), f"data/gt/fighters: {n} files",
                    "" if n >= len(CAST) else "python -m ssbm.gt.fighters export   (setup runs it)"))
    n = len(list((DATA / "gt" / "stages").glob("*.json")))
    out.append(Item("gt", "stages", n > 0, f"data/gt/stages: {n}",
                    "" if n else "python -m ssbm.gt.stages export   (setup runs it)"))
    ok = (DATA / "gt" / "common.json").exists()
    out.append(Item("gt", "common", ok, "data/gt/common.json" + ("" if ok else " missing"),
                    "" if ok else "python -m ssbm.gt.common   (setup runs it)"))
    return out


# ---- Dolphin ------------------------------------------------------------------------------------------------------------
def dolphin_dir() -> Path:
    d = os.environ.get("SSBM_DOLPHIN_DIR")          # as ssbm.engine.felk.resolve_dolphin_dir
    if not d:
        return EXTERNAL / "dolphin-scripting"
    return Path(d) if Path(d).is_absolute() else (REPO / d).resolve()


def file_version(p: Path) -> tuple[int, ...] | None:
    """A Windows file's version (major, minor, build, private), or None."""
    if os.name != "nt" or not p.is_file():
        return None
    import ctypes
    v = ctypes.windll.version
    n = v.GetFileVersionInfoSizeW(str(p), None)
    if not n:
        return None
    buf = ctypes.create_string_buffer(n)
    if not v.GetFileVersionInfoW(str(p), 0, n, buf):
        return None
    ptr, ln = ctypes.c_void_p(), ctypes.c_uint()
    if not v.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)) or not ptr.value:
        return None
    ms, ls = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))[2:4]
    return ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF


def vc_runtime_missing() -> list[str]:
    """The C++ runtime files Dolphin.exe needs that Windows would not find (in Dolphin's folder or System32, at
    version VC_MIN or newer). Empty off Windows."""
    if os.name != "nt":
        return []
    places = [dolphin_dir(), Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"]
    return [n for n in VC_DLLS if not any((file_version(d / n) or (0,))[:2] >= VC_MIN for d in places)]


def _vc_item() -> Item:
    miss = vc_runtime_missing()
    return Item("dolphin", "Microsoft C++ runtime (Dolphin needs it)", not miss,
                "present" if not miss else "missing or too old: " + ", ".join(miss),
                "" if not miss else f"python -m ssbm.doctor setup --dolphin   (runs Microsoft's installer, {VC_REDIST_URL}; "
                                    "Windows asks for permission once)")


def _fetch_vc_runtime() -> bool:
    """Microsoft's Visual C++ Redistributable (x64): downloaded, its Authenticode signature checked to be Microsoft's
    and valid, then run with /passive (a progress bar, no questions; Windows asks for permission)."""
    import urllib.request
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    exe = EXTERNAL / "vc_redist.x64.exe"
    print(f"   downloading {VC_REDIST_URL}")
    req = urllib.request.Request(VC_REDIST_URL, headers={"User-Agent": config.USER_AGENT})
    tmp = exe.with_suffix(".part")
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
        shutil.copyfileobj(r, f)
    tmp.replace(exe)
    ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:VC_EXE; "
          "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') { 'ok' } "
          "else { 'bad ' + $s.Status }")
    sig = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                         text=True, env={**os.environ, "VC_EXE": str(exe)}, creationflags=_NO_WINDOW)
    if sig.stdout.strip() != "ok":
        print(f"   the installer's signature is not Microsoft's ({sig.stdout.strip() or sig.stderr.strip()[:200]}): "
              "not run. Install the Visual C++ Redistributable (x64) from microsoft.com by hand")
        exe.unlink(missing_ok=True)
        return False
    print("   installing Microsoft's Visual C++ runtime: Windows will ask for permission once")
    rc = subprocess.call([str(exe), "/install", "/passive", "/norestart"])
    exe.unlink(missing_ok=True)
    if rc not in (0, 1638, 3010):          # 1638: a newer one is installed; 3010: done, a restart is advised
        print(f"   the installer stopped with code {rc} (1602: permission was refused). Run setup again to retry")
        return False
    return not vc_runtime_missing()


def _dolphin(gt_ok: bool) -> list[Item]:
    d = dolphin_dir()
    ok = (d / "Dolphin.exe").exists() and (d / "python-embed").is_dir()
    out = [Item("dolphin", "Felk's scripting Dolphin", ok, _rel(d) + ("" if ok else ": no Dolphin.exe + python-embed"),
                "" if ok else f"python -m ssbm.doctor setup --dolphin   (or unpack {DOLPHIN_ASSET} from {DOLPHIN_PAGE} "
                              f"into {_rel(EXTERNAL / 'dolphin-scripting')})")]
    if os.name == "nt":
        out.append(_vc_item())
    try:
        from .engine import codes
        kinds = codes.DEFAULT.split(",")
        if "ucf" in kinds or "slippi" in kinds:
            ref = Path(codes.REFERENCE)
            fix = ('set codes_replay = "path/to/any Slippi online game.slp" in local.toml (the replay carries the UCF '
                   "codes), or fetch public ranked games (python -m ssbm.replay.ranked fetch FOX master-master --max 5 "
                   "--yes: the first one is used), or SSBM_CODES=none to run vanilla 1.02")
            if not ref.is_file():
                out.append(Item("dolphin", "UCF codes", False, f"no replay to read them from ({_rel(ref)})", fix))
            elif gt_ok:
                try:
                    codes.patches("ucf")
                    out.append(Item("dolphin", "UCF codes", True, f"from {_rel(ref)}"))
                except Exception as e:  # noqa: BLE001
                    out.append(Item("dolphin", "UCF codes", False, f"{_rel(ref)}: {type(e).__name__}: {e}", fix))
        else:
            out.append(Item("dolphin", "gameplay codes", True, f"SSBM_CODES={codes.DEFAULT} (no UCF)", needed=False))
    except Exception as e:  # noqa: BLE001 - the decomp or a config file is missing: reported by its own item
        out.append(Item("dolphin", "UCF codes", False, f"not checked ({type(e).__name__}: {e})", "", needed=False))
    return out


def _frame_data() -> Item:
    from .scenario import CAST
    n = len(list((DATA / "gt" / "live").glob("*.json")))
    return Item("dolphin", "engine-measured frame data", n >= len(CAST), f"data/gt/live: {n} of {len(CAST)} fighters",
                "" if n >= len(CAST) else "python -m ssbm.gt.live --sections moves,landing,throws,ledge [--only Fx,Sk]; "
                "python -m ssbm.gt.live_specials [--only Fx,Sk]   (Dolphin: SSBM_ENGINE=dolphin; MCP frame_data reads it)", needed=False)


# ---- sim ----------------------------------------------------------------------------------------------------------------
def wsl_distro() -> str:
    return os.environ.get("SSBM_WSL_DISTRO", "Ubuntu-24.04")        # as ssbm.engine.sim.DISTRO


def sim_built() -> bool:
    """The sim has been built from this checkout: the layout dump of its headers exists (`python -m ssbm.sim build`
    writes it last). A file test, so callers that only pick a default backend pay nothing."""
    lay = DATA / "simlight" / "layout"
    return (lay / "native.txt").exists() and (lay / "gc.txt").exists()


def _wsl_probe(distro: str) -> dict[str, str] | None:
    # no shell variables or double quotes: wsl.exe hands the line to a shell of its own before bash sees it
    tests = [(t, f"command -v {t}") for t in WSL_TOOLS] + [("python3-venv", "python3 -m ensurepip --version"),
                                                           ("lib", f"test -f {SIM_LIB}"),
                                                           ("data", f"test -f {SIM_DATA}/manifest.json")]
    script = "; ".join(f"{cmd} >/dev/null 2>&1 && echo {name} ok || echo {name} missing" for name, cmd in tests)
    try:
        r = _run(["wsl.exe", "-d", distro, "--", "bash", "-lc", script], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode:
        return None
    return dict(ln.split(" ", 1) for ln in r.stdout.decode("utf-8", "replace").splitlines() if " " in ln)


NATIVE_FIX = ("python -m ssbm.doctor setup --sim   (builds it on Windows itself: downloads a portable compiler, 78 MB, "
              "and upstream's source at the pinned commit; no WSL, no admin rights, a few minutes)")


def _sim_checked(chk: Path, cmd: str) -> Item:
    if chk.exists():
        res = json.loads(chk.read_text(encoding="utf-8"))
        bad = [k for k, v in res.items() if v.get("n_diffs")]
        ok = bool(res) and not bad                   # an empty record proves nothing
        return Item("sim", "sim = Dolphin", ok, f"last check: {len(res) - len(bad)}/{len(res)} cases equal"
                    + (f"; differ: {', '.join(bad)}" if bad else ""), "" if ok else cmd, needed=False)
    return Item("sim", "sim = Dolphin", False, "never checked here",
                f"{cmd}   (needs the Dolphin engine too; do not trust sim results before it says all cases match)",
                needed=False)


def _sim_native() -> list[Item]:
    """The sim built on Windows itself (ssbm.sim.native), when this PC uses it."""
    from .sim import native
    return [Item("sim", "melee-sim-light", True, f"built on Windows itself ({_rel(native.home())}), game data extracted, "
                                                 "layouts dumped"),
            _sim_checked(native.check_file(), "python -m ssbm.sim check --native")]


def _sim() -> list[Item]:
    from .sim import native
    if native.enabled() and native.built():
        return _sim_native()
    distro = wsl_distro()
    if os.name != "nt" or not shutil.which("wsl.exe"):
        return [Item("sim", "melee-sim-light", False, "not built (and no WSL on this PC)",
                     NATIVE_FIX if os.name == "nt" else "bash scripts/simlight/build.sh")]
    try:
        r = _run(["wsl.exe", "-l", "-q"], timeout=30)
        names = r.stdout.replace(b"\x00", b"").decode("utf-8", "replace").split() if r.returncode == 0 else []
    except (OSError, subprocess.TimeoutExpired):
        names = []
    if distro not in names:
        return [Item("sim", "melee-sim-light", False, f"not built (WSL has no distro {distro}: "
                                                      f"{', '.join(names) or 'none'})", NATIVE_FIX)]
    out = [Item("sim", "WSL", True, distro)]
    probe = _wsl_probe(distro)
    if probe is None:
        return out + [Item("sim", "build tools", False, f"{distro} did not answer", f"wsl -d {distro}   (start it once by hand)")]
    missing = [t for t in WSL_TOOLS + ("python3-venv",) if probe.get(t) != "ok"]
    out.append(Item("sim", "build tools", not missing, "gcc-13 clang make git rsync python3-venv" if not missing
                    else "missing: " + " ".join(missing),
                    "" if not missing else f"wsl -d {distro} -u root -- apt-get install -y gcc-13 clang make git rsync python3-venv"))
    built = probe.get("lib") == "ok" and probe.get("data") == "ok" and sim_built()
    what = [n for n, good in (("library", probe.get("lib") == "ok"), ("game data", probe.get("data") == "ok"),
                              ("layout dump", sim_built())) if not good]
    out.append(Item("sim", "melee-sim-light", built, "built, game data extracted, layouts dumped" if built
                    else "not built yet: no " + ", ".join(what),
                    "" if built else "python -m ssbm.sim build   (clones upstream at the pinned commit, applies "
                                     "scripts/simlight/patches, builds, extracts the game data from your ISO)"))
    out.append(_sim_checked(DATA / "simlight" / "check.json", "python -m ssbm.sim check"))
    return out


# ---- replays ------------------------------------------------------------------------------------------------------------
_SET_COUNTS: dict[str, tuple[int, int, int]] = {}      # index.json path -> (mtime_ns, size, games)


def replay_sets() -> dict[str, int]:
    """Cached replay sets -> games, without importing numpy (as the MCP tool replay_sets counts them). An index is
    megabytes of JSON and the app asks on every refresh, so a set's count is kept until its index file changes."""
    out = {}
    cache = DATA / "cache" / "frames"
    for d in sorted(cache.iterdir()) if cache.exists() else []:
        f = d / "index.json"
        try:
            st = f.stat()
        except OSError:
            continue
        hit = _SET_COUNTS.get(str(f))
        if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
            g = json.loads(f.read_text(encoding="utf-8")).get("games", {})
            hit = _SET_COUNTS[str(f)] = (st.st_mtime_ns, st.st_size, sum(1 for m in g.values() if not m.get("error")))
        out[d.name.replace("__", "/")] = hit[2]
    return out


def _replays() -> list[Item]:
    sets = replay_sets()
    out = [Item("replays", "frame cache", bool(sets),
                ", ".join(f"{k} ({v})" for k, v in sets.items()) if sets else "no set cached",
                "" if sets else "put .slp files in data/replays/<name>, then python -m ssbm.replay.corpus build --sets <name>"
                                "   (your own games: --sets mine)")]
    me = config.me_code()
    out.append(Item("replays", "your connect code", bool(me), "set" if me else "not set",
                    "" if me else 'me_code = "ABCD#123" in local.toml (picks your port in the set "mine")', needed=False))
    return out


# ---- the whole check ----------------------------------------------------------------------------------------------------
def check(wsl: bool = True) -> list[Item]:
    """Every item, in stage order. wsl=False skips the WSL probe (the sim stage is then judged by sim_built alone)."""
    items = _base()
    gt = [_iso()] + _decomp()
    if all(i.ok for i in gt if i.needed):
        gt += _generated()
    else:
        gt.append(Item("gt", "generated data", False, "needs the ISO and the decomp first", ""))
    items += gt
    gt_ok = all(i.ok for i in gt if i.needed)
    items += _dolphin(gt_ok)
    try:
        items.append(_frame_data())
    except Exception:  # noqa: BLE001
        pass
    from .sim import native
    if wsl:
        items += _sim()
    elif native.enabled() and native.built():
        items += _sim_native()
    else:
        items.append(Item("sim", "melee-sim-light", sim_built(), "layout dump " + ("present" if sim_built() else "missing"),
                          "" if sim_built() else NATIVE_FIX if os.name == "nt" else "python -m ssbm.sim build"))
    items += _replays()
    return items


def ready(items: list[Item]) -> dict[str, str]:
    """stage -> "" when it is usable, else what holds it back (the first gap, with its fix). The engines and the
    replay tools need base and gt as well as their own items."""
    own = {s: next((f"{i.name}: {i.detail}" + (f" -> {i.fix}" if i.fix else "") for i in items
                    if i.stage == s and i.needed and not i.ok), "") for s in STAGES}
    out = {}
    for s in STAGES:
        before = [] if s == "base" else ["base"] if s == "gt" else ["base", "gt"]
        out[s] = next((own[b] for b in before if own[b]), "") or own[s]
    return out


def _cmd(text: str) -> str:
    """A fix as this PC runs it: inside melee.exe there is no `python`, the .exe answers `-m` and script paths itself."""
    if not getattr(sys, "frozen", False):
        return text
    import re
    return re.sub(r"\bpython (?=-m |scripts[/\\])", "melee.exe ", text)


def report(items: list[Item]) -> str:
    lines = [f"doctor: {REPO}", ""]
    for s, title in STAGES.items():
        lines.append(title)
        for i in (x for x in items if x.stage == s):
            lines.append(f"  {'ok  ' if i.ok else 'MISS' if i.needed else 'note'}  {i.name}: {i.detail}")
            if i.fix and not i.ok:
                lines.append(f"        fix: {_cmd(i.fix)}")
        lines.append("")
    rd = ready(items)
    lines.append("Works now: " + (", ".join(s for s in STAGES if s != "base" and not rd[s]) or "nothing yet"))
    todo = [s for s in STAGES if rd[s]]
    if todo:
        lines.append("Not yet:   " + ", ".join(todo))
        lines.append(f"Next:      {_cmd(rd[todo[0]].split(' -> ')[-1])}")
    return "\n".join(lines)


# ---- setup --------------------------------------------------------------------------------------------------------------
def _say(msg: str) -> None:
    print(f"== {msg}", flush=True)


def _write_local_toml(iso: Path) -> bool:
    """iso_path in local.toml: the file is made when there is none; in an existing one (the app wrote your character
    there, or it was copied from local.toml.example) only that key is set, every other line stays."""
    p = REPO / "local.toml"
    if not iso.is_file():
        print(f"   {iso} does not exist")
        return False
    iso = Path(os.path.abspath(iso))            # a path typed relative to this folder must hold from any other
    new = not p.exists()
    config.set_local("iso_path", iso.as_posix())
    print(f"   wrote {p}" if new else f"   set iso_path in {p}")
    return True


def _fetch_decomp_archive() -> bool:
    """Without git: GitHub's archive of the pinned commit (5 MB), unpacked into external/melee-decomp. The commit is
    in the URL and GitHub stamps it into the zip's comment and top folder, which is what is checked (the archive's
    bytes are generated on request, so there is no fixed file hash to pin)."""
    import urllib.request
    import zipfile
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    tmp = EXTERNAL / "melee-decomp.zip.part"
    print(f"   downloading {DECOMP_ZIP}")
    req = urllib.request.Request(DECOMP_ZIP, headers={"User-Agent": config.USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
        shutil.copyfileobj(r, f)
    top = f"melee-{DECOMP_REV}/"
    try:
        with zipfile.ZipFile(tmp) as zf:
            names = zf.namelist()
            if zf.comment.decode("ascii", "replace").strip() != DECOMP_REV or not all(n.startswith(top) for n in names):
                print(f"   the archive is not commit {DECOMP_REV[:7]}: not unpacked")
                return False
            for n in names:
                rel = n[len(top):]
                if not rel or n.endswith("/"):
                    continue
                out = DECOMP / rel
                if DECOMP.resolve() not in out.resolve().parents:
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(zf.read(n))
    finally:
        tmp.unlink(missing_ok=True)
    (DECOMP / ".rev").write_text(DECOMP_REV + "\n", encoding="utf-8")
    return True


def _fetch_decomp() -> bool:
    """external/melee-decomp at DECOMP_REV: one commit, no history (git fetch --depth 1 of that commit; where git is
    not installed, the commit's archive from GitHub)."""
    if not shutil.which("git"):
        try:
            return _fetch_decomp_archive()
        except OSError as e:
            print(f"   download failed ({e})")
            return False
    DECOMP.mkdir(parents=True, exist_ok=True)
    g = ["git", "-C", str(DECOMP)]
    steps = [["git", "init", "-q", str(DECOMP)], g + ["remote", "add", "origin", DECOMP_URL],
             g + ["fetch", "-q", "--depth", "1", "origin", DECOMP_REV], g + ["checkout", "-q", "-f", "FETCH_HEAD"]]
    if (DECOMP / ".git").exists():
        # A run that was cut short (the window closed, the download dropped, setup cancelled) leaves git's lock files
        # behind, and git then refuses every later fetch ("another git process seems to be running"), so setup could
        # never finish. This folder is only filled here, and only while its sources are missing, so a lock is stale.
        for lock in (DECOMP / ".git").rglob("*.lock"):
            try:
                lock.unlink()
            except OSError:
                pass
        named = subprocess.run(g + ["remote", "get-url", "origin"], capture_output=True, creationflags=_NO_WINDOW)
        steps = steps[2:] if named.returncode == 0 else steps[1:]       # cut short before the remote was named
    for s in steps:
        if subprocess.call(s):
            print("   failed: " + " ".join(s))
            return False
    return True


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _unpackers(archive: Path, dest: Path) -> list[list[str]]:
    seven = [shutil.which(n) for n in ("7z", "7zz", "7za", "7zr")]
    seven += [str(Path(os.environ.get(v, "")) / "7-Zip" / "7z.exe") for v in ("ProgramFiles", "ProgramFiles(x86)")
              if os.environ.get(v)]
    out = [[s, "x", "-y", f"-o{dest}", str(archive)] for s in seven if s and Path(s).exists()]
    tar = shutil.which("tar")                      # Windows 11's bsdtar reads .7z; Windows 10's has no LZMA
    return out + ([[tar, "-xf", str(archive), "-C", str(dest)]] if tar else [])


def _fetch_7zr() -> Path | None:
    """7-Zip's own standalone console unpacker (0.6 MB) into external/, for a PC with no 7-Zip: one pinned release,
    SHA-256 checked. Returns its path, or None when the download fails the check."""
    import urllib.request
    exe = EXTERNAL / "7zr.exe"
    if exe.exists() and _sha256(exe) == SEVENZR_SHA256:
        return exe
    print(f"   no 7-Zip on this PC: downloading its standalone unpacker {SEVENZR_URL}")
    req = urllib.request.Request(SEVENZR_URL, headers={"User-Agent": config.USER_AGENT})
    tmp = exe.with_suffix(".part")
    try:
        with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f)
    except OSError as e:
        print(f"   download failed ({e})")
        tmp.unlink(missing_ok=True)
        return None
    if _sha256(tmp) != SEVENZR_SHA256:
        tmp.unlink()
        print("   its SHA-256 is not the pinned one: not used")
        return None
    tmp.replace(exe)
    return exe


def _fetch_dolphin() -> bool:
    """Download the release asset to external/, verify its SHA-256, unpack it into external/dolphin-scripting."""
    import urllib.request
    dest = EXTERNAL / "dolphin-scripting"
    archive = EXTERNAL / DOLPHIN_ASSET
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    if not (archive.exists() and _sha256(archive) == DOLPHIN_SHA256):
        print(f"   downloading {DOLPHIN_URL}")
        req = urllib.request.Request(DOLPHIN_URL, headers={"User-Agent": config.USER_AGENT})
        tmp = archive.with_suffix(".part")
        with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f)
        if _sha256(tmp) != DOLPHIN_SHA256:
            tmp.unlink()
            print(f"   the download's SHA-256 is not the release's ({DOLPHIN_SHA256}): not unpacked. Get it by hand from "
                  f"{DOLPHIN_PAGE}")
            return False
        tmp.replace(archive)
    dest.mkdir(parents=True, exist_ok=True)

    def unpack(cmds: list[list[str]]) -> bool:
        for cmd in cmds:
            try:
                _run(cmd, timeout=600)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if (dest / "Dolphin.exe").exists() and (dest / "python-embed").is_dir():
                archive.unlink()
                print(f"   unpacked into {_rel(dest)}")
                return True
        return False

    if unpack(_unpackers(archive, dest)):
        return True
    seven = _fetch_7zr()
    if seven and unpack([[str(seven), "x", "-y", f"-o{dest}", str(archive)]]):
        return True
    print(f"   {_rel(archive)} is downloaded and verified, but nothing here can unpack a .7z: unpack it into "
          f"{_rel(dest)} with 7-Zip (7-zip.org), then run the doctor again")
    return False


def setup(iso: str | None = None, dolphin: bool = False, sim: bool = False) -> int:
    """The steps that need no decision, each only when its result is missing. Returns the final check's exit code.
    sim: build melee-sim-light on Windows itself (ssbm.sim.native.build) unless a sim is already built here; it needs
    the disc image and the decomp, so it comes last."""
    if iso:
        _say("local.toml")
        _write_local_toml(Path(iso).expanduser())
    if not (DECOMP / "src" / "melee" / "ft" / "types.h").exists():
        _say(f"decomp -> {_rel(DECOMP)} (commit {DECOMP_REV[:7]})")
        _fetch_decomp()
    if dolphin and not (dolphin_dir() / "Dolphin.exe").exists():
        _say(f"Felk's scripting Dolphin -> {_rel(EXTERNAL / 'dolphin-scripting')}")
        try:
            _fetch_dolphin()
        except OSError as e:
            print(f"   download failed ({e}): get {DOLPHIN_ASSET} from {DOLPHIN_PAGE}")
    if dolphin and vc_runtime_missing():
        _say("Microsoft's Visual C++ runtime (Dolphin cannot start without it)")
        try:
            _fetch_vc_runtime()
        except OSError as e:
            print(f"   download or install failed ({e}): install the Visual C++ Redistributable (x64) from microsoft.com")
    if _iso().ok and all(i.ok for i in _decomp() if i.needed):
        for item, mod, args in zip(_generated(), ("ssbm.gt.fighters", "ssbm.gt.stages", "ssbm.gt.common"),
                                   (["export"], ["export"], [])):
            if not item.ok:
                _say(f"python -m {mod} {' '.join(args)}".rstrip())
                subprocess.call([sys.executable, "-m", mod] + args, cwd=REPO)
    if sim:
        from .sim import native
        if native.built() or sim_built():
            pass
        elif not (_iso().ok and all(i.ok for i in _decomp() if i.needed)):
            print("   the sim is built after the disc image and the decomp are in place: see the check below")
        else:
            _say(f"melee-sim-light, built on this PC -> {_rel(native.home())}")
            try:
                native.build(say=lambda m: print(f"   {m.removeprefix('== ')}", flush=True))
            except native.NativeError as e:
                print(f"   the sim was not built: {e}")
            except OSError as e:
                print(f"   the sim was not built (download or file error: {e}); run setup again to resume")
    print()
    items = check()
    print(report(items))
    return 1 if ready(items)["gt"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.doctor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="check", choices=["check", "setup"])
    ap.add_argument("--iso", help="setup: your NTSC 1.02 disc image; written to local.toml as iso_path")
    ap.add_argument("--dolphin", action="store_true", help="setup: download Felk's scripting Dolphin (24 MB)")
    ap.add_argument("--sim", action="store_true",
                    help="setup: build the sim on Windows itself (78 MB compiler download, a few minutes; no WSL)")
    ap.add_argument("--json", action="store_true", help="check: items and stage readiness as JSON")
    a = ap.parse_args(argv)
    if a.cmd == "setup":
        return setup(a.iso, a.dolphin, a.sim)
    items = check()
    if a.json:
        print(json.dumps({"repo": str(REPO), "items": [asdict(i) for i in items], "ready": ready(items)}, indent=1))
    else:
        print(report(items))
    return 1 if ready(items)["gt"] else 0


if __name__ == "__main__":
    sys.exit(main())
