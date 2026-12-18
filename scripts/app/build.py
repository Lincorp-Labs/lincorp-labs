"""Build melee.exe: the terminal app Lincorp Labs (ssbm.app) as one Windows file, for someone with no Python.

    python scripts/app/build.py            # -> dist/app/melee.exe (+ its SHA-256), about a minute
    python scripts/app/build.py --check    # only list what would go in, and run the privacy scan

Run it from an exported folder (not the source repository it is exported from). What goes into the .exe: Python itself, numpy, and this folder's own files as a
payload that the .exe unpacks next to itself on first run (scripts/app/launcher.py says where and why). What cannot
go in, and is set up on the recipient's PC by the app's first run: anything derived from a disc image (data/), the
decomp, Dolphin and the sim (pinned downloads, see ssbm/doctor.py).

The build is reproducible from this one script: it makes its own virtual environment under build/app/venv with the
pinned PyInstaller and numpy below, collects the payload from the files of this folder (git's list when it is a git
checkout, else every file outside data/, external/ and build folders), refuses to continue if a payload file carries
a personal path, e-mail address or connect code, and runs PyInstaller in one-file console mode.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYINSTALLER = "6.22.3"
NUMPY = "2.4.4"
SKIP_DIRS = {"data", "external", "build", "dist", ".git", ".venv", "__pycache__", ".claude", ".pytest_cache"}
SKIP_FILES = re.compile(r"(^|/)local\.toml$|\.(slp|slpz|iso|gcm|ciso|sav|dol|gguf|pyc|exe|zip|7z)$", re.I)
# strings that must never ship: a Windows or Unix user folder, an e-mail address, a Slippi connect code
PRIVATE = [re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!you\b|name\b|me\b|USER\b|Public\b|x\b)[A-Za-z0-9._-]+", re.I),
           re.compile(r"/home/(?!you\b|user\b|name\b)[a-z0-9._-]+/", re.I),
           re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9-]+\.(?:com|net|org|gg|io|me)\b"),
           re.compile(r"\b(?!ABCD#123\b)[A-Z]{2,8}#\d{1,3}\b")]
ALLOWED = {"noreply@anthropic.com"}


def payload_files() -> list[str]:
    if (ROOT / "scripts" / "share" / "core.py").exists():
        raise SystemExit("this checkout is not a release tree: build from an exported copy")
    if (ROOT / ".git").exists():
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, check=True).stdout.decode("utf-8", errors="surrogateescape")
        files = [f for f in out.split("\0") if f and (ROOT / f).is_file()]
    else:
        files = []
        for d, dirs, names in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".venv")]
            files += [(Path(d) / n).relative_to(ROOT).as_posix() for n in names]
    keep = [f for f in files if f.startswith(".claude/skills/")]      # the Claude Code skill (launcher.claude_files)
    return sorted({f for f in files if not SKIP_FILES.search(f) and not set(f.split("/")[:-1]) & SKIP_DIRS} | set(keep))


def privacy_problems(files: list[str]) -> list[str]:
    probs = []
    for f in files:
        text = (ROOT / f).read_bytes().decode("utf-8", errors="replace")
        for pat in PRIVATE:
            for m in pat.finditer(text):
                if m.group(0) in ALLOWED:
                    continue
                probs.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)!r}")
    return probs


def stdlib_imports(files: list[str]) -> tuple[list[str], list[str]]:
    """Every standard-library module the payload imports (the .exe must carry them: PyInstaller does not see the
    payload's code), and any third-party import other than numpy (reported, not bundled)."""
    std, other = set(), set()
    names = sys.stdlib_module_names
    for f in files:
        if not f.endswith(".py"):
            continue
        try:
            tree = ast.parse((ROOT / f).read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            mods = []
            if isinstance(n, ast.Import):
                mods = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and not n.level and n.module:
                mods = [n.module] + [f"{n.module}.{a.name}" for a in n.names if _is_module(f"{n.module}.{a.name}")]
            for m in mods:
                top = m.split(".")[0]
                if top in names:
                    std.add(m if m.count(".") < 2 else ".".join(m.split(".")[:2]))
                elif top not in ("ssbm", "numpy", "dolphin", "__future__"):
                    other.add(top)
    return sorted(std), sorted(other)


def _is_module(name: str) -> bool:
    """from x import y: y is a submodule (to be bundled) and not a class or function of x."""
    import importlib.util
    try:
        return name.split(".")[0] in sys.stdlib_module_names and importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def build_id(files: list[str]) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.encode() + b"\0" + (ROOT / f).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:16]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="list the payload and run the privacy scan only")
    ap.add_argument("--python", default=sys.executable, help="the Python to build with (default: this one)")
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "app")
    a = ap.parse_args(argv)

    files = payload_files()
    probs = privacy_problems(files)
    std, other = stdlib_imports(files)
    print(f"payload: {len(files)} files, {sum((ROOT / f).stat().st_size for f in files) // 1024} KB, build {build_id(files)}")
    if other:
        print("imports that are not bundled (optional in the code, or used only inside Dolphin / WSL): " + ", ".join(other))
    for p in probs:
        print("  PRIVATE", p)
    if probs:
        print(f"{len(probs)} personal string(s) in the payload: nothing is built until they are gone")
        return 1
    if a.check:
        print("\n".join(files))
        return 0

    work = ROOT / "build" / "app"
    stage = work / "payload"
    if stage.exists():
        shutil.rmtree(stage)
    for f in files:
        (stage / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, stage / f)
    (stage / "BUILD").write_text(build_id(files) + "\n", encoding="utf-8")

    venv = work / "venv"
    py = venv / "Scripts" / "python.exe"
    if not py.exists():
        subprocess.check_call([a.python, "-m", "venv", str(venv)])
    subprocess.check_call([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                           f"pyinstaller=={PYINSTALLER}", f"numpy=={NUMPY}"])
    hidden = [x for m in std + ["numpy"] for x in ("--hidden-import", m)]
    vfile = work / "version.txt"            # the .exe's Windows properties (Product name: Lincorp Labs)
    vfile.write_text(version_resource(), encoding="utf-8")
    cmd = [str(py), "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console", "--name", "melee",
           "--distpath", str(a.out), "--workpath", str(work / "work"), "--specpath", str(work),
           "--version-file", str(vfile), "--add-data", f"{stage}{os.pathsep}payload", "--exclude-module", "ssbm", *hidden,
           str(ROOT / "scripts" / "app" / "launcher.py")]
    env = dict(os.environ, PYTHONHASHSEED="1", SOURCE_DATE_EPOCH="1764720000")
    subprocess.check_call(cmd, cwd=work, env=env)
    exe = a.out / "melee.exe"
    digest = sha256(exe)
    (a.out / "melee.exe.sha256").write_text(f"{digest}  melee.exe\n", encoding="utf-8")
    print(f"\n{exe}: {exe.stat().st_size / 1e6:.1f} MB, SHA-256 {digest}")
    return 0


def version_resource() -> str:
    """PyInstaller's version-file text: the app's name and version from ssbm/app/__init__.py (read, not imported)."""
    src = (ROOT / "ssbm" / "app" / "__init__.py").read_text(encoding="utf-8")
    name = re.search(r'^NAME = "([^"]+)"', src, re.M).group(1)
    ver = re.search(r'^VERSION = "([^"]+)"', src, re.M).group(1)
    nums = tuple(int(x) for x in (ver.split(".") + ["0"] * 4)[:4])
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                    date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('ProductName', '{name}'), StringStruct('FileDescription', '{name}'),
      StringStruct('ProductVersion', '{ver}'), StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'melee'), StringStruct('OriginalFilename', 'melee.exe')])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"""


if __name__ == "__main__":
    sys.exit(main())
