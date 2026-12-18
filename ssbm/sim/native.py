"""melee-sim-light built and run natively on Windows: no WSL, no installed compiler, nothing of upstream redistributed.

    python -m ssbm.sim build --native      # fetch the toolchain and the pinned source, patch, build, extract, dump layouts
    python -m ssbm.sim check --native      # the same 15 cases against Dolphin, on the native library
    SSBM_SIM_NATIVE=1 ...                  # any EnginePool / SimEngine user: workers are Windows processes, not wsl.exe

What `build()` does on the user's own machine (everything under home(): data/simlight/win, or SSBM_SIM_NATIVE_DIR):
  1. toolchain   Zig (one portable zip from ziglang.org, verified by SHA-256; no installer, no admin rights), used as a
                 C compiler: `zig clang` (the bare clang driver, so each file gets exactly its optimization level:
                 `zig cc` rewrites -O1/-O2/-O3 to its own modes and adds UBSan traps at -O0) and `zig cc` to link
                 (it builds the mingw-w64 runtime it links against).
  2. source      GitHub's archive of the pinned commit (MSL_REV, the one scripts/simlight/build.sh pins), verified by
                 recomputing the commit's git tree hash from the archive's files (MSL_TREE). melee-sim-light has no
                 license: it is fetched and built here, never shipped.
  3. patches     scripts/simlight/patches/*.patch applied in Python (no git needed), scripts/simlight/hook/*.c copied
                 in, as build.sh does in WSL.
  4. library     upstream's Makefile `python-release` profile reproduced file by file (the -O0 / -O1 / -O2 / -O3 lists,
                 -ffp-contract=off, the two fused-multiply-add files; two places where clang needs telling what
                 gcc does by itself are at OWN_LIBM and TRIGF_CLANG), plus what Windows needs: the POSIX shim
                 scripts/simlight/hook/win/msl_win_compat.c (mmap, mprotect, dladdr, dl_iterate_phdr, realpath: the
                 five files that use them were found by compiling, upstream's sources are not edited), -mno-ms-bitfields
                 (records laid out as on Linux), and the build's two generated C files made by upstream's own
                 generators from DWARF read in Python (ssbm.sim.coffdwarf: there is no readelf / llvm-dwarfdump here).
  5. game data   scripts/simlight/extract.py (from the user's own disc image, read only), used in place from
                 data/simlight/raw.
  6. layouts     clang's record-layout dumps of the decomp (ppc32) and of this build (x86_64-windows-gnu) into
                 home()/layout, with native_abi.json (`long` is 4 bytes here, 8 in the WSL build): the address map
                 comes from this build, not from the WSL one.

Which sim a process uses: SSBM_SIM_NATIVE=1 the native one, =0 the WSL one; unset, the native one only when it is
built and the WSL one is not (so a machine that has both keeps WSL unless asked). ssbm.engine.sim.SimEngine starts
the same worker (ssbm/sim/worker.py) with worker_env(): SSBM_SIM_LIB, SSBM_SIM_DATA, SSBM_SIM_LAYOUT.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from ..config import DATA, DECOMP, REPO, USER_AGENT

MSL_REV = "45bae153e56ad39551df114541b9cb5a981655f9"       # as scripts/simlight/build.sh (checked in fetch_source)
MSL_TREE = "8a0f738419f7f06dca453659caa827cf0042ceae"      # git rev-parse MSL_REV^{tree}
MSL_URL = f"https://github.com/kyhavlov/melee-sim-light/archive/{MSL_REV}.zip"
# Zig 0.14.1 (clang 19.1.7): name, size and digest from https://ziglang.org/download/index.json, 2026-12-03
ZIG_VERSION = "0.14.1"
ZIG_NAME = f"zig-x86_64-windows-{ZIG_VERSION}"
ZIG_URL = f"https://ziglang.org/download/{ZIG_VERSION}/{ZIG_NAME}.zip"
ZIG_SHA256 = "554f5378228923ffd558eac35e21af020c73789d87afeabf4bfd16f2e6feed2c"
ZIG_BYTES = 82229343
BUILD_VERSION = "1"            # bump to force a fresh source tree and a full rebuild
SIMLIGHT = REPO / "scripts" / "simlight"
COMPAT = SIMLIGHT / "hook" / "win" / "msl_win_compat.c"
TARGET = "x86_64-w64-windows-gnu"
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
# the parts of upstream's tree the build reads (the archive is verified whole, then only these are unpacked)
WANTED = ("src/", "tools/__init__.py", "tools/build/", "tools/data/")


class NativeError(RuntimeError):
    pass


# ---- where things are ---------------------------------------------------------------------------------------------------
def home() -> Path:
    return Path(os.environ.get("SSBM_SIM_NATIVE_DIR") or DATA / "simlight" / "win")


def zig() -> Path:
    return home() / "toolchain" / ZIG_NAME / "zig.exe"


def src_root() -> Path:
    return home() / "src"                      # upstream's tree (src/, tools/), patched


def build_dir() -> Path:
    return home() / "build"


def library() -> Path:
    return build_dir() / "libmelee_core.dll"


def layout_dir() -> Path:
    return home() / "layout"


def data_dir() -> Path:
    return DATA / "simlight"                   # the library appends /raw (scripts/simlight/extract.py writes it)


def check_file() -> Path:
    return home() / "check.json"


def built() -> bool:
    """The native sim is usable: library, game data and both layout dumps. File tests only."""
    lay = layout_dir()
    return (library().exists() and (data_dir() / "raw" / "manifest.json").exists()
            and (lay / "native.txt").exists() and (lay / "gc.txt").exists())


def enabled() -> bool:
    """This process runs the sim natively (module docstring: SSBM_SIM_NATIVE, else built here and WSL's is not)."""
    v = os.environ.get("SSBM_SIM_NATIVE", "")
    if v:
        return v.lower() not in ("0", "false", "no")
    wsl_layout = DATA / "simlight" / "layout"
    return os.name == "nt" and built() and not ((wsl_layout / "native.txt").exists() and (wsl_layout / "gc.txt").exists())


def worker_env() -> dict[str, str]:
    return {"SSBM_SIM_LIB": str(library()), "SSBM_SIM_DATA": str(data_dir()), "SSBM_SIM_LAYOUT": str(layout_dir())}


def worker_command() -> list[str]:
    """What starts ssbm/sim/worker.py on Windows; its own arguments follow. SSBM_SIM_PYTHON names another interpreter.
    A frozen app (sys.frozen: there is no python.exe) is started again with --ssbm-sim-worker as its first argument,
    which its entry point must hand to ssbm.sim.worker.main() (see worker.main's docstring)."""
    py = os.environ.get("SSBM_SIM_PYTHON")
    if py:
        return [py, str(REPO / "ssbm" / "sim" / "worker.py")]
    if getattr(sys, "frozen", False):
        return [sys.executable, "--ssbm-sim-worker"]
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe") and Path(exe[:-5] + ".exe").exists():
        exe = exe[:-5] + ".exe"
    return [exe, str(REPO / "ssbm" / "sim" / "worker.py")]


def activate() -> None:
    """Make this process and its children use the native sim: SSBM_SIM_NATIVE=1 and the worker's paths in os.environ
    (ssbm.sim.layout.active_dir() and ssbm.sim.ffi read them)."""
    os.environ["SSBM_SIM_NATIVE"] = "1"
    os.environ.update(worker_env())


def _run(args: list, cwd: Path | None = None, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run([str(a) for a in args], cwd=cwd, env=env, capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if check and r.returncode:
        raise NativeError(f"{Path(str(args[0])).name} {args[1]} failed ({r.returncode}):\n{(r.stderr or r.stdout)[-3000:]}")
    return r


def _zig_env() -> dict:
    """Zig's caches inside home(), so nothing is written elsewhere on the user's disk."""
    return dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(home() / "zig-cache" / "global"),
                ZIG_LOCAL_CACHE_DIR=str(home() / "zig-cache" / "local"))


# ---- downloads ----------------------------------------------------------------------------------------------------------
def _download(url: str, dest: Path, sha256: str | None, say) -> None:
    import urllib.request
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
        total, got, shown = int(r.headers.get("Content-Length") or 0), 0, time.time()
        for block in iter(lambda: r.read(1 << 20), b""):
            f.write(block)
            h.update(block)
            got += len(block)
            if time.time() - shown > 5:
                shown = time.time()
                say(f"   {got >> 20} MB" + (f" of {total >> 20}" if total else ""))
    if sha256 and h.hexdigest() != sha256:
        tmp.unlink()
        raise NativeError(f"{url}: SHA-256 {h.hexdigest()}, expected {sha256}; nothing was unpacked")
    tmp.replace(dest)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch_toolchain(say=print) -> Path:
    """Zig, unpacked under home()/toolchain. The archive is verified before anything is unpacked."""
    if zig().exists():
        return zig()
    archive = home() / "downloads" / f"{ZIG_NAME}.zip"
    if not archive.exists() or _sha256(archive) != ZIG_SHA256:
        say(f"== downloading Zig {ZIG_VERSION} ({ZIG_BYTES >> 20} MB) from {ZIG_URL}")
        _download(ZIG_URL, archive, ZIG_SHA256, say)
    say("== unpacking Zig")
    dest = home() / "toolchain"
    tmp = dest / (ZIG_NAME + ".unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(archive) as z:
        for i in z.infolist():
            if not i.filename.startswith(ZIG_NAME + "/") or ".." in i.filename.split("/"):
                raise NativeError(f"{archive.name}: unexpected entry {i.filename!r}")
        z.extractall(tmp)
    shutil.rmtree(dest / ZIG_NAME, ignore_errors=True)
    (tmp / ZIG_NAME).replace(dest / ZIG_NAME)
    shutil.rmtree(tmp, ignore_errors=True)
    archive.unlink()                           # 82 MB that the unpacked copy replaces
    return zig()


def git_tree_hash(z: zipfile.ZipFile, prefix: str) -> str:
    """The git tree id of an archive's files (blob ids from the contents, modes from the zip's Unix attributes): equal
    to the commit's tree exactly when every file and file name is the commit's."""
    tree: dict = {}
    for i in z.infolist():
        if i.is_dir():
            continue
        if not i.filename.startswith(prefix):
            raise NativeError(f"archive entry outside {prefix}: {i.filename!r}")
        data, mode = z.read(i), i.external_attr >> 16
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data).digest()
        git_mode = b"120000" if stat.S_ISLNK(mode) else b"100755" if mode & 0o111 else b"100644"
        node, parts = tree, i.filename[len(prefix):].split("/")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = (git_mode, blob)

    def walk(node: dict) -> bytes:
        entries = []
        for name, v in node.items():
            n = name.encode()
            entries.append((n + b"/", b"40000", n, walk(v)) if isinstance(v, dict) else (n, v[0], n, v[1]))
        body = b"".join(mode + b" " + n + b"\0" + sha for _key, mode, n, sha in sorted(entries))
        return hashlib.sha1(b"tree %d\0" % len(body) + body).digest()

    return walk(tree).hex()


def _stamp() -> str:
    h = hashlib.sha256((MSL_REV + BUILD_VERSION).encode())
    for p in sorted(SIMLIGHT.glob("patches/*.patch")) + sorted(SIMLIGHT.glob("hook/*.c")) + [COMPAT]:
        h.update(p.name.encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def fetch_source(say=print) -> Path:
    """Upstream's tree at MSL_REV under src_root(), with our patches and hooks; redone from the verified archive
    whenever a patch, a hook or MSL_REV changes (the object files go with it)."""
    m = re.search(r"REV=\$\{MSL_REV:-([0-9a-f]{40})\}", (SIMLIGHT / "build.sh").read_text(encoding="utf-8"))
    if not m or m[1] != MSL_REV:
        raise NativeError(f"scripts/simlight/build.sh pins {m[1] if m else '?'}, ssbm.sim.native {MSL_REV}: set both "
                          "(and MSL_TREE) to the commit `python -m ssbm.sim check` was proven on")
    root, want = src_root(), _stamp()
    stamp = root / ".msl_stamp"
    if stamp.exists() and stamp.read_text(encoding="utf-8") == want:
        return root
    archive = home() / "downloads" / f"melee-sim-light-{MSL_REV}.zip"
    prefix = f"melee-sim-light-{MSL_REV}/"

    def verified() -> bool:
        try:
            with zipfile.ZipFile(archive) as z:
                return git_tree_hash(z, prefix) == MSL_TREE
        except (OSError, zipfile.BadZipFile, NativeError):
            return False

    if not verified():
        say(f"== downloading melee-sim-light {MSL_REV[:7]} from {MSL_URL}")
        _download(MSL_URL, archive, None, say)
        if not verified():
            archive.unlink()
            raise NativeError(f"{MSL_URL}: the archive's files do not hash to the pinned tree {MSL_TREE}; nothing "
                              "was unpacked")
    say("== unpacking and patching the source")
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(build_dir() / "obj", ignore_errors=True)
    files = []
    with zipfile.ZipFile(archive) as z:
        for i in z.infolist():
            rel = i.filename[len(prefix):]
            if i.is_dir() or not rel.startswith(WANTED):
                continue
            if ".." in rel.split("/") or stat.S_ISLNK(i.external_attr >> 16):
                raise NativeError(f"archive entry not unpacked: {rel!r}")
            # src/Runtime (the game's own) and src/runtime (the port's) are one folder on a case-insensitive disk, as
            # on macOS, where upstream builds the same way; no file name is in both. The list keeps the real names.
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(i))
            files.append(rel)
    low = [f.lower() for f in files]
    if len(set(low)) != len(low):
        raise NativeError("two archive files differ only in case: they cannot both be unpacked on this disk")
    for p in sorted(SIMLIGHT.glob("patches/*.patch")):
        for rel in apply_patch(p.read_text(encoding="utf-8"), root):
            if rel.lower() not in low:
                files.append(rel)
                low.append(rel.lower())
        say(f"   applied {p.name}")
    for c in sorted(SIMLIGHT.glob("hook/*.c")):
        shutil.copyfile(c, root / "src" / "runtime" / c.name)
        files.append(f"src/runtime/{c.name}")
        say(f"   copied {c.name}")
    (root / ".msl_files.json").write_text(json.dumps(sorted(set(files))), encoding="utf-8")
    stamp.write_text(want, encoding="utf-8")
    return root


# ---- patches (unified diffs, applied without git) -----------------------------------------------------------------------
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def apply_patch(text: str, root: Path) -> list[str]:
    """Apply a unified diff (git's or diff -u's, paths a/... b/...) to files under root; returns the paths touched.
    Every hunk must match its context exactly, at its line or near it (an earlier patch may have moved it)."""
    lines = text.replace("\r\n", "\n").split("\n")
    touched, k = [], 0
    while k < len(lines):
        if not (lines[k].startswith("--- ") and k + 1 < len(lines) and lines[k + 1].startswith("+++ ")):
            k += 1
            continue
        old, new = (ln[4:].split("\t")[0].strip() for ln in lines[k:k + 2])
        k += 2
        rel = new[2:] if new.startswith("b/") else new
        if ".." in rel.split("/") or rel.startswith("/") or new == "/dev/null":
            raise NativeError(f"patch path {new!r} is not applied")
        path = root / rel
        src = [] if old == "/dev/null" else path.read_text(encoding="utf-8").split("\n")
        shift = 0
        while k < len(lines) and (m := _HUNK.match(lines[k])):
            k += 1
            n_old, n_new = int(m[2] or 1), int(m[4] or 1)
            before, after = [], []
            while (len(before) < n_old or len(after) < n_new) and k < len(lines):
                ln = lines[k]
                k += 1
                if ln.startswith("\\"):
                    continue
                tag, body = ln[:1] or " ", ln[1:]
                if tag in " -":
                    before.append(body)
                if tag in " +":
                    after.append(body)
            at = int(m[1]) - 1 + shift if n_old else int(m[1]) + shift
            for d in sorted(range(-200, 201), key=abs):
                if 0 <= at + d and src[at + d:at + d + len(before)] == before:
                    src[at + d:at + d + len(before)] = after
                    shift += d + len(after) - len(before)
                    break
            else:
                raise NativeError(f"patch hunk for {rel} at line {m[1]} does not apply (made for {MSL_REV[:7]})")
        if old == "/dev/null" and src and src[-1] != "":
            src.append("")                     # a new file ends with a newline
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(src), encoding="utf-8", newline="\n")
        touched.append(rel)
    return touched


# ---- the build ----------------------------------------------------------------------------------------------------------
def _cc() -> list[str]:
    """The bare clang driver with the headers `zig cc -target x86_64-windows-gnu` would give it (read from its -v)."""
    z = zig().parent
    inc = [z / "lib" / "include"] + [z / "lib" / "libc" / "include" / d for d in
                                     ("x86_64-windows-gnu", "generic-mingw", "x86_64-windows-any", "any-windows-any")]
    return ([str(zig()), "clang", f"--target={TARGET}", "-nostdinc"]
            + [x for p in inc if p.is_dir() for x in ("-isystem", str(p))]
            + ["-D__MSVCRT_VERSION__=0xE00", "-D_WIN32_WINNT=0x0a00"])


def _cpp(gen: Path, stubs: Path) -> list[str]:
    """Upstream's PYTHON_CPPFLAGS (paths relative to src_root(), the compiler's working directory), the shim's stub
    headers first, records laid out as on Linux."""
    c = "src"
    return ["-mno-ms-bitfields", "-DBUGFIX", "-include", f"{c}/platform/compat.h", "-include", str(stubs / "msl_win_force.h"),
            f"-I{stubs}", f"-I{c}", f"-I{c}/platform/include", f"-I{c}/melee", f"-I{c}/melee/ft/chara", f"-I{c}/sysdolphin",
            f"-I{c}/Runtime", f"-I{c}/extern/dolphin/include", "-DMSL_CORE_NATIVE", f"-I{gen}", "-DMSL_CORE_SHARED"]


# upstream's NATIVE_RELEASE_CFLAGS, less what only ELF means (-fPIC, -fno-pie), -g (no effect on the code) and the
# two no-unwind-table flags (Win64 unwinding needs the tables)
CFLAGS = ["-O1", "-std=gnu11", "-fgnu89-inline", "-fno-short-enums", "-fno-strict-aliasing", "-ffp-contract=off",
          "-ffunction-sections", "-fdata-sections", "-w", "-fomit-frame-pointer", "-fcf-protection=none",
          "-Werror=implicit-function-declaration", "-Wno-int-conversion", "-Wno-incompatible-pointer-types", "-mfma",
          "-DMSL_NATIVE_INLINE_FMADDS", "-fvisibility=hidden"]
# The game's own libm (src/MSL, src/runtime: these nine are defined in the library) must be what every call reaches:
# the compiler is told nothing about them. gcc-13 in the WSL build turns a sinf / cosf pair on one angle into glibc's
# sincosf (camera.c, lbspdisplay.c, dolphin_mtx.c, viewer.c), whose values differ from the game's on 27% of angles,
# and clang folds a call on a constant with the build machine's libm (viewer.c's acosf(-1)); NOTES "Native sim".
OWN_LIBM = ("sinf", "cosf", "tanf", "atan2f", "acosf", "asinf", "atanf", "powf", "expf")
CFLAGS += [f"-fno-builtin-{f}" for f in OWN_LIBM]
ARCH = ["-march=native", "-mtune=native"]      # RELEASE_ARCH_FLAGS: the library is built on the machine that runs it
FMA = ["-O2", "-ffp-contract=fast", "-fno-builtin-sinf", "-fno-builtin-cosf", "-mfma"]
# trigf.c under clang: no implicit fusing. Upstream's flags allow it for both files, and gcc (the WSL build) then
# fuses only a multiply and an add of one basic block, which in trigf.c is nothing: every fused operation of the
# retail code is written out there as __fmadds. clang also fuses across the ?: of
#     z = (2 / pi) * x;  n = negative ? (int) (z - 0.5f) : (int) (z + 0.5f);
# where retail multiplies, then adds (DOL 0x80326404 fmuls, 0x80326410 fsubs), so at an angle where z +- 0.5 falls on
# an integer (odd multiples of 45 degrees: Fox's reflector turn steps through them) it picked the other quadrant and
# a sine a few units in the last place off; ECB widths and hurt capsules followed (2026-12-04, equal.py). math.c
# keeps the flag: its polynomials are written as a * b + c and both compilers fuse them alike (data/simlight/win/
# probe/ops.py counts the operations per function).
TRIGF_CLANG = ["-ffp-contract=off"]
# the release profile's per-object levels (Makefile NATIVE_RELEASE_O1_OBJS / _O2_OBJS / _OPT_OBJS), by object name
O1 = {"gameplay/melee/mp/mpcoll"}
O2 = {"gameplay/melee/lb/lb_00B0", "src/runtime/camera"}
O3 = {"gameplay/melee/ft/ftanim", "gameplay/melee/lb/lbspdisplay", "gameplay/melee/lb/lbvector", "gameplay/melee/mp/mplib",
      "gameplay/sysdolphin/baselib/fobj", "gameplay/sysdolphin/baselib/jobj", "src/api", "src/platform/dolphin_mtx",
      "src/runtime/fighter_pose", "src/runtime/observation", "src/runtime/ppc_sqrt", "src/runtime/relocation",
      "src/runtime/savestate", "src/runtime/viewer", "src/runtime/wire", "generated/native_dat_layout",
      "generated/match_reloc_layout"}


_DEAD_MAGIC = 0x6D736C5F64650000               # + k: the number in stand-in k of msl_win_unresolved.c (build_library)


def object_flags(obj: str) -> list[str]:
    """The optimization flags of one object, in the order make appends them (the last -O wins)."""
    extra: list[str] = []
    if obj in ("gameplay/MSL/trigf", "src/runtime/math"):
        extra += FMA
    if obj == "gameplay/MSL/trigf":
        extra += ARCH + TRIGF_CLANG
    if ((obj.startswith("gameplay/melee/ft/") and obj != "gameplay/melee/ft/ftanim")
            or obj.startswith("gameplay/melee/it/") or obj == "gameplay/sysdolphin/baselib/quatlib"):
        extra += ["-O0"]                       # NATIVE_RELEASE_O0_OBJS
    for names, level in ((O1, "-O1"), (O2, "-O2"), (O3, "-O3")):
        if obj in names:
            extra += [level] + ARCH
    return CFLAGS + extra


def sources() -> list[tuple[str, str]]:
    """(object name, source path relative to src_root()) of the python-release library, by the Makefile's rules:
    the game's own roots as gameplay/..., api.c, platform, runtime (not main.c), stubs and python_api.c as src/...."""
    files = json.loads((src_root() / ".msl_files.json").read_text(encoding="utf-8"))
    out = []
    for f in files:
        if not f.endswith(".c") or not f.startswith("src/"):
            continue
        rel = f[4:-2]
        top = rel.split("/")[0]
        if top in ("MSL", "MetroTRK", "Runtime", "melee", "sysdolphin"):
            out.append((f"gameplay/{rel}", f))
        elif rel in ("api", "python_api") or top in ("platform", "stubs") or (top == "runtime" and rel != "runtime/main"):
            out.append((f"src/{rel}", f))
    return out


class _FakeDwarfdump:
    """In place of the subprocess module inside upstream's generators: `llvm-dwarfdump --debug-info OBJ` answered by
    ssbm.sim.coffdwarf."""
    PIPE = subprocess.PIPE

    @staticmethod
    def run(command, **_kw):
        from . import coffdwarf
        return subprocess.CompletedProcess(command, 0, stdout=coffdwarf.dump(Path(command[-1])))


def _generate(root: Path, gen: Path, cpp: list[str], say) -> None:
    """The two generated C files, native_dat_layout.c and match_reloc_layout.c, by upstream's own generators
    (tools/build) from the DWARF of two small objects; run in this process (a frozen app has no python.exe)."""
    done = gen / ".done"
    if done.exists():
        return
    gen.mkdir(parents=True, exist_ok=True)
    types = {}
    for name in ("native_dat_types", "match_reloc_types"):
        types[name] = gen / f"{name}.o"
        _run(_cc() + cpp + ["-g", "-gdwarf-4", "-w", "-fno-eliminate-unused-debug-types", "-std=gnu11", "-c",
                            f"tools/build/{name}.c", "-o", types[name]], cwd=root)
    ppc = str(root / "tools" / "build" / "ppc_layout.json")
    jobs = [("tools.build.generate_native_dat_layout", ["--ppc", ppc, "--native", str(types["native_dat_types"]),
                                                        "--output", str(gen / "native_dat_layout.c")]),
            ("tools.build.generate_match_reloc_layout", ["--object", str(types["match_reloc_types"]), "--types",
                                                         str(root / "src" / "runtime" / "relocation_types.def"),
                                                         "--output", str(gen / "match_reloc_layout.c")])]
    _with_upstream_tools(root, jobs)
    done.write_text("ok", encoding="utf-8")
    say("   generated the DAT and relocation layouts")


def _with_upstream_tools(root: Path, jobs: list[tuple[str, list[str]]]) -> None:
    import importlib
    saved_argv, saved_path = sys.argv, list(sys.path)
    for m in [m for m in sys.modules if m == "tools" or m.startswith("tools.")]:
        del sys.modules[m]
    sys.path.insert(0, str(root))
    try:
        g = importlib.import_module("tools.build.generate_native_dat_layout")
        g._dwarf_tool = lambda: "llvm-dwarfdump"
        g.subprocess = _FakeDwarfdump
        for mod, argv in jobs:
            sys.argv = [mod] + argv
            importlib.import_module(mod).main()
    finally:
        sys.argv, sys.path[:] = saved_argv, saved_path
        for m in [m for m in sys.modules if m == "tools" or m.startswith("tools.")]:
            del sys.modules[m]


def _stub_headers(stubs: Path) -> None:
    """The include folder that stands in for the three POSIX headers: each defines its section of the shim."""
    (stubs / "sys").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(COMPAT, stubs / "msl_win_compat.c")
    for name, macro in (("sys/mman.h", "MMAN"), ("dlfcn.h", "DLFCN"), ("link.h", "LINK"), ("msl_win_force.h", "REALPATH")):
        (stubs / name).write_text(f'#define MSL_WIN_COMPAT_{macro}\n#include "{"../" if "/" in name else ""}msl_win_compat.c"\n',
                                  encoding="utf-8")


def check_cpu(say=print) -> None:
    """The release profile compiles fused multiply-adds in (-mfma, as upstream's does on x86-64): a processor without
    them (before 2013, and some budget models since) cannot run the library. Asked of the processor itself, by a
    program built with the toolchain (which also proves the toolchain works here)."""
    d = build_dir() / "cpucheck"
    d.mkdir(parents=True, exist_ok=True)
    (d / "cpucheck.c").write_text(
        "#include <cpuid.h>\nint main(void) { unsigned a, b, c, d;\n"
        "  if (!__get_cpuid(1, &a, &b, &c, &d)) return 2;\n  return (c >> 12) & 1 ? 0 : 1; }\n", encoding="utf-8")
    _run([zig(), "cc", "-target", "x86_64-windows-gnu", "-O2", d / "cpucheck.c", "-o", d / "cpucheck.exe"], env=_zig_env())
    rc = _run([d / "cpucheck.exe"], check=False).returncode
    if rc:
        raise NativeError("this processor has no FMA instructions (needed by the sim's release build): the sim cannot "
                          "run here; the Dolphin engine can")


def build_library(say=print, jobs: int | None = None) -> Path:
    root, bd = src_root(), build_dir()
    gen, stubs, objdir = bd / "generated", bd / "include", bd / "obj"
    _stub_headers(stubs)
    cpp = _cpp(gen, stubs)
    cc = _cc()
    # msl_command_fields.h first: clang hosts read the big-endian command words through it (lb/inlines.h)
    if not (gen / "msl_command_fields.h").exists():
        gen.mkdir(parents=True, exist_ok=True)
        _with_upstream_tools(root, [("tools.build.generate_command_accessors",
                                     ["--ppc", str(root / "tools" / "build" / "ppc_layout.json"), "--output",
                                      str(gen / "msl_command_fields.h")])])
    _generate(root, gen, cpp, say)
    todo = [(obj, [src], cpp + object_flags(obj) + (["-D_GNU_SOURCE"] if obj.endswith(("/savestate", "/id")) else []))
            for obj, src in sources()]
    todo += [(f"generated/{n}", [gen / f"{n}.c"], cpp + object_flags(f"generated/{n}"))
             for n in ("native_dat_layout", "match_reloc_layout")]
    todo.append(("win/msl_win_compat", [COMPAT], ["-O2", "-w", "-fvisibility=hidden"] + [f"-DMSL_WIN_COMPAT_{m}" for m in
                                                                 ("IMPL", "MMAN", "DLFCN", "LINK", "REALPATH")]))

    def compile_one(job) -> tuple[str, str | None]:
        obj, src, flags = job
        out = objdir / (obj + ".o")
        args = cc + flags + ["-c"] + [str(s) for s in src] + ["-o", str(out)]
        sig = hashlib.sha1("\0".join(args).encode()).hexdigest()
        mark = out.with_suffix(".sig")
        if out.exists() and mark.exists() and mark.read_text(encoding="utf-8") == sig:
            return obj, None
        out.parent.mkdir(parents=True, exist_ok=True)
        r = _run(args, cwd=root, check=False)
        if r.returncode:
            return obj, (r.stderr or r.stdout)[-2000:]
        mark.write_text(sig, encoding="utf-8")
        return obj, ""

    t0, n_done, failed = time.time(), 0, []
    say(f"== compiling {len(todo)} files")
    with concurrent.futures.ThreadPoolExecutor(jobs or os.cpu_count() or 4) as ex:
        for obj, err in ex.map(compile_one, todo):
            n_done += 1
            if err:
                failed.append((obj, err))
            if n_done % 100 == 0:
                say(f"   {n_done} / {len(todo)}  ({time.time() - t0:.0f} s)")
    if failed:
        raise NativeError(f"{len(failed)} file(s) did not compile, first {failed[0][0]}:\n{failed[0][1]}")
    say(f"== linking ({time.time() - t0:.0f} s of compiling)")
    objects = [objdir / (obj + ".o") for obj, _s, _f in todo]
    rsp = bd / "objects.rsp"
    tmp = bd / "libmelee_core.new.dll"
    probe = bd / "libmelee_core.reach.dll"

    def link(extra: list[Path], out: Path = tmp, strip: bool = False) -> subprocess.CompletedProcess:
        rsp.write_text("\n".join('"' + o.as_posix() + '"' for o in objects + extra), encoding="utf-8")
        return _run([zig(), "cc", "-target", "x86_64-windows-gnu", "-shared", "-O2"] + (["-s"] if strip else [])
                    + [f"@{rsp}", "-o", out], env=_zig_env(), check=False)

    # The game's renderer, menus and other modes call functions upstream leaves out. Its ELF link never sees those
    # calls: --gc-sections drops the unreferenced functions first. A COFF link resolves every symbol before it drops
    # anything, so the names it reports missing get a stand-in that stops loudly (gen/msl_win_unresolved.c), each
    # carrying its own 8-byte number in its code. That none of them can be reached is then proven by a second link:
    # stripped, lld drops what nothing references (zig passes no /DEBUG, so /OPT:REF is on), and none of the numbers
    # may be left in that image. The library that is used is the first link: nothing dropped and, above all, no
    # identical functions folded into one (/OPT:ICF comes with /OPT:REF; the game compares callback pointers, and the
    # ELF build folds nothing).
    dead = gen / "msl_win_unresolved.c"
    dead_obj = objdir / "win" / "msl_win_unresolved.o"
    r = link([dead_obj] if dead_obj.exists() else [])
    names = sorted(set(re.findall(r"undefined symbol: (\S+)", r.stderr)))
    if r.returncode and names and not dead_obj.exists():
        dead.write_text("#include <stdio.h>\n#include <stdlib.h>\n"
                        "__attribute__((noinline)) static void gone(unsigned long long id) {\n"
                        '    fprintf(stderr, "melee-sim-light: function %llu of msl_win_unresolved.c is not part of this '
                        'build\\n", id & 0xFFFF);\n    abort();\n}\n'
                        + "".join(f"void {n}(void) {{ gone(0x{_DEAD_MAGIC + k:X}ULL); }}   /* {k} */\n"
                                  for k, n in enumerate(names)), encoding="utf-8")
        _run(cc + ["-O1", "-w", "-ffunction-sections", "-fvisibility=hidden", "-c", dead, "-o", dead_obj], cwd=root)
        r = link([dead_obj])
    if r.returncode:
        raise NativeError(f"the library did not link:\n{(r.stderr or r.stdout)[-3000:]}")
    if dead_obj.exists():
        stubbed = re.findall(r"^void (\w+)\(void\) \{ gone", dead.read_text(encoding="utf-8"), re.M)
        marks = [(_DEAD_MAGIC + k).to_bytes(8, "little") for k in range(len(stubbed))]
        obj_bytes = dead_obj.read_bytes()
        r2 = link([dead_obj], probe, strip=True)
        if r2.returncode:
            raise NativeError(f"the reachability link failed:\n{(r2.stderr or r2.stdout)[-3000:]}")
        image = probe.read_bytes()
        if any(obj_bytes.count(m) != 1 for m in marks) or len(image) >= tmp.stat().st_size:
            raise NativeError("the stand-ins for the left-out functions do not carry their numbers as expected, or the "
                              "stripped link dropped nothing: the check that none is referenced cannot be made")
        live = [n for n, m in zip(stubbed, marks) if m in image]
        if live:
            raise NativeError(f"live code references {len(live)} symbol(s) upstream does not define: {live[:20]}")
        say(f"   {len(stubbed)} functions of the parts upstream leaves out: none reachable from the library's exports")
    for junk in list(bd.glob("libmelee_core.new.*")) + list(bd.glob("libmelee_core.reach.*")) + list(bd.glob("*.lib")):
        if junk != tmp:
            junk.unlink()                      # the import libraries and the .pdb lld writes next to them
    _probe(tmp)
    tmp.replace(library())
    return library()


def _probe(dll: Path) -> None:
    """The linked library loads and exports what ssbm.sim.ffi calls (checked in a child process: a library that
    cannot load must not take this one down)."""
    code = ("import ctypes, sys\nlib = ctypes.CDLL(sys.argv[1])\n"
            "for n in ('msl_batch_create', 'msl_batch_step', 'msl_batch_save', 'msl_hook_fighter_ptr', 'msl_hook_sizes',"
            " 'msl_hook_request_motion', 'msl_batch_core', 'msl_stretch_run'):\n    getattr(lib, n)\n"
            "ctypes.c_int.in_dll(lib, 'msl_savestate_verify')\n"
            "buf = (ctypes.c_uint32 * 3)()\nlib.msl_hook_sizes(buf, 3)\nprint(list(buf))\n")
    if getattr(sys, "frozen", False):          # no interpreter to start: load it here
        import ctypes
        lib = ctypes.CDLL(str(dll))
        for n in ("msl_batch_create", "msl_hook_sizes", "msl_stretch_run"):
            getattr(lib, n)
        return
    r = _run([sys.executable, "-c", code, dll], check=False)
    if r.returncode:
        raise NativeError(f"the linked library does not load or lacks an export:\n{(r.stderr or r.stdout)[-1500:]}")


# ---- game data and layouts ----------------------------------------------------------------------------------------------
def extract_data(say=print) -> None:
    """data/simlight/raw from the user's disc image, by scripts/simlight/extract.py with upstream's extractor taken
    from src_root() (the image is only read)."""
    if (data_dir() / "raw" / "manifest.json").exists():
        return
    import importlib.util
    say("== extracting the game data from the disc image")
    spec = importlib.util.spec_from_file_location("_simlight_extract", SIMLIGHT / "extract.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SIM = src_root()
    saved = sys.argv
    for m in [m for m in sys.modules if m == "tools" or m.startswith("tools.")]:
        del sys.modules[m]
    try:
        sys.argv = ["extract.py"]
        mod.main()
    finally:
        sys.argv = saved


def dump_layouts(say=print) -> dict:
    """gc.txt and native.txt (+ typedefs, wrapped) in layout_dir(), from this toolchain's clang, and the map."""
    from . import layout
    if not (DECOMP / "src" / "melee" / "ft" / "types.h").exists():
        raise NativeError(f"{DECOMP} is missing: python -m ssbm.doctor setup fetches the decomp (the GameCube side of "
                          "the address map is read from its headers)")
    out = layout_dir()
    gen, stubs = build_dir() / "generated", build_dir() / "include"
    gc_args, gc_cwd = layout._clang("gc")
    native = (_cc() + ["-xc"] + _cpp(gen, stubs) + ["-std=gnu11", "-fgnu89-inline", "-fno-short-enums", "-w",
                                                    "-fsyntax-only"], src_root())
    say("== dumping the struct layouts")
    for target, clang in (("gc", ([str(zig()), "clang"] + gc_args[1:], gc_cwd)), ("native", native)):
        left = layout.dump(target, out, clang=clang, abi={"long": 4} if target == "native" else None)
        if left:
            say(f"   {target}: unresolved (left as gaps): {left[:10]}")
    (out / "map.json").unlink(missing_ok=True)
    (out / "sim.rev").write_text(MSL_REV + "\n", encoding="utf-8")
    m = layout.build(out)
    for r, v in m["roots"].items():
        say(f"   {r}: {len(v['leaves'])} members paired, {len(v['unpaired'])} without a sim counterpart")
    return m


def build(say=print, jobs: int | None = None) -> int:
    """Everything, in order; each step is skipped when its result is already there. Returns 0, or raises NativeError
    with what to tell the user."""
    if os.name != "nt":
        raise NativeError("the native build is for Windows (elsewhere: scripts/simlight/build.sh)")
    t0 = time.time()
    times = {}
    for name, step in (("toolchain", lambda: fetch_toolchain(say)), ("cpu", lambda: check_cpu(say)),
                       ("source", lambda: fetch_source(say)), ("library", lambda: build_library(say, jobs)),
                       ("data", lambda: extract_data(say)), ("layouts", lambda: dump_layouts(say))):
        t = time.time()
        step()
        times[name] = round(time.time() - t, 1)
    info = {"rev": MSL_REV, "zig": ZIG_VERSION, "built": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": times,
            "library_bytes": library().stat().st_size}
    (home() / "build.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    say(f"== native sim built in {time.time() - t0:.0f} s: {library()}")
    return 0


def status(say=print) -> None:
    say(f"native sim ({'in use' if enabled() else 'not in use: SSBM_SIM_NATIVE=1 or --native selects it'}): {home()}")
    info = home() / "build.json"
    if library().exists() and info.exists():
        i = json.loads(info.read_text(encoding="utf-8"))
        say(f"  library: built {i['built']} with Zig {i['zig']} from {i['rev'][:7]}, {i['library_bytes'] >> 20} MB")
    else:
        say("  library: not built (python -m ssbm.sim build --native)")
    chk = check_file()
    if chk.exists():
        res = json.loads(chk.read_text(encoding="utf-8"))
        bad = [k for k, v in res.items() if v.get("n_diffs")]
        say(f"  last check: {len(res) - len(bad)}/{len(res)} cases equal" + (f"; differ: {bad}" if bad else ""))
    else:
        say("  last check: none (python -m ssbm.sim check --native)")
