"""Entry point of melee.exe, Lincorp Labs (built by scripts/app/build.py with PyInstaller, one file).

Started with no arguments (a double-click) it opens the clickable app in your browser and prints its local address in
this window; `melee.exe --terminal` gives the numbered menus here instead.

The .exe holds Python, numpy and a copy of this folder's code (ssbm/, scripts/simlight, scenarios, NOTES.md) as its
payload. It cannot hold the things that come from your disc image or from other projects: those are made or fetched
on your PC into a folder of plain files next to the .exe, `melee-files` (set MELEE_HOME to put it elsewhere; if the
.exe's folder is not writable, %LOCALAPPDATA%/MeleeLab is used):

    melee-files/ssbm, scripts, scenarios   the code, unpacked from the .exe (replaced when a newer .exe is run)
    melee-files/local.toml                 your settings (the path to your disc image)
    melee-files/data                       generated from your disc image
    melee-files/external                   downloads: the decomp, Dolphin, the sim's compiler and source
    melee-files/NOTES.md                   the notes the app searches (yours to add to; never overwritten)

The code runs from that folder, not from inside the .exe, because it finds its data next to itself, the engine
workers are files Dolphin and WSL open by path, and helpers start `python -m module` children: the .exe answers
those itself (`melee.exe -m ssbm.doctor`, `melee.exe script.py`, and `melee.exe --ssbm-sim-worker ...` for a sim
built on Windows), so no Python needs to be installed.

Developing without Python: put melee.exe in the root of a source checkout (a git clone, or the repository's ZIP from
GitHub, unpacked). It sees ssbm/ and pyproject.toml next to itself and runs that folder's own code: nothing is unpacked
over it and its tracked files are left alone, so `melee.exe -m ssbm.doctor setup`, `melee.exe scripts/mcp_smoke.py`
and the app all run your edits. The .exe's Python carries the standard-library modules the shipped code imports, and
numpy; a change that imports anything else needs a real Python.
"""
import multiprocessing
import os
import runpy
import shutil
import sys
from pathlib import Path


def exe_dir() -> Path:
    return Path(sys.executable).resolve().parent


def is_checkout(d: Path) -> bool:
    return (d / "ssbm" / "__init__.py").is_file() and (d / "pyproject.toml").is_file() and not (d / "BUILD").exists()


def source_home() -> Path | None:
    """The source checkout this .exe runs in place of its own payload, or None. MELEE_SOURCE carries it to children."""
    env = os.environ.get("MELEE_SOURCE")
    if env:
        return Path(env)
    if os.environ.get("MELEE_HOME"):
        return None
    return exe_dir() if is_checkout(exe_dir()) else None


def payload() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "payload"


def _writable(d: Path) -> bool:
    try:
        d.mkdir(parents=True, exist_ok=True)
        t = d / f".write-test-{os.getpid()}"    # a name of its own: two starts at once must not delete each other's
        t.write_text("x", encoding="utf-8")
        t.unlink()
        return True
    except OSError:
        return False


def home() -> Path:
    env = os.environ.get("MELEE_HOME")
    if env:
        return Path(env)
    side = exe_dir() / "melee-files"
    if _writable(side):
        return side
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MeleeLab"


def unpack(h: Path) -> None:
    """Copy the code out of the .exe when this .exe's build differs from what is in the folder. Only code folders are
    replaced; data/, external/, local.toml and an existing NOTES.md are never touched, and .claude (the skill) is
    copied over what is there, so Claude Code's own settings in it stay."""
    src = payload()
    build = (src / "BUILD").read_text(encoding="utf-8").strip()
    mark = h / "BUILD"
    if mark.exists() and mark.read_text(encoding="utf-8").strip() == build:
        return
    h.mkdir(parents=True, exist_ok=True)
    for p in src.iterdir():
        dst = h / p.name
        if p.is_dir():
            if dst.exists() and p.name != ".claude":
                shutil.rmtree(dst)
            shutil.copytree(p, dst, dirs_exist_ok=True)
        elif p.name == "NOTES.md" and dst.exists() or p.name == "CLAUDE.md":
            continue                             # CLAUDE.md is claude_files' (it keeps a user's edits)
        elif p.name != "BUILD":
            shutil.copyfile(p, dst)
    mark.write_text(build + "\n", encoding="utf-8")


CLAUDE_MD = """# Lincorp Labs (from melee.exe)

This folder was unpacked by melee.exe. There is no Python on this PC: the .exe is the Python. Wherever the
melee-question skill or a doc says `python ARGS`, run `"{exe}" ARGS` instead (for example `"{exe}" -m ssbm.doctor`).
The melee MCP tools (.mcp.json) are served by the same .exe. The user's settings are local.toml; never edit data/ or
external/ by hand.
"""
# every CLAUDE.md text a release has written (append the old one here when CLAUDE_MD changes): a file still equal to
# one of them, for any .exe path, is ours to replace; anything else is the user's
SHIPPED_CLAUDE_MD = [CLAUDE_MD]
REPO_CLAUDE_MD = "# Lincorp Labs: Notes For Claude Code"     # the repo's own, which unpack copied out until 0.1.3


def _shipped(text: str) -> bool:
    import re
    if text.startswith(REPO_CLAUDE_MD):
        return True
    return any(re.fullmatch(re.escape(t).replace(re.escape("{exe}"), r"[^\r\n\"]+"), text.replace("\r\n", "\n"))
               for t in SHIPPED_CLAUDE_MD)


def _claude_md(h: Path, exe: str) -> None:
    """CLAUDE.md for this .exe: written when missing or still as shipped; a user-edited one is kept, and the new text
    goes beside it as CLAUDE.new.md (said once, on stderr: stdout is the MCP server's channel in a child process)."""
    md, text = h / "CLAUDE.md", CLAUDE_MD.replace("{exe}", exe)
    cur = md.read_text(encoding="utf-8", errors="replace") if md.exists() else None
    if cur == text:
        return
    if cur is None or _shipped(cur):
        md.write_text(text, encoding="utf-8")
        return
    new = h / "CLAUDE.new.md"
    if not new.exists() or new.read_text(encoding="utf-8", errors="replace") != text:
        new.write_text(text, encoding="utf-8")
        print(f"Your edited {md} was kept; this version's text is in {new.name} beside it (merge what you want).",
              file=sys.stderr)


def claude_files(h: Path) -> None:
    """Let Claude Code, started in this folder, use the tools without Python: .mcp.json runs the MCP server through this
    .exe (checked on every start and rewritten when it differs, since the .exe may have moved), and a CLAUDE.md says
    so (_claude_md: rewritten while it is as shipped, kept once the user edits it). The skill itself comes in the payload (.claude/skills)."""
    import json
    exe = str(Path(sys.executable).resolve())
    if not getattr(sys, "frozen", False):
        return
    cfg = {"mcpServers": {"melee": {"type": "stdio", "command": exe, "args": ["-m", "ssbm.mcp.server"],
                                    "env": {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}}}}
    try:
        mcp, text = h / ".mcp.json", json.dumps(cfg, indent=2) + "\n"
        # every child process (python -m ..., each sim worker) comes through here too: writing only a changed file
        # keeps them from emptying it under a Claude Code that is reading it
        if not mcp.exists() or mcp.read_text(encoding="utf-8") != text:
            mcp.write_text(text, encoding="utf-8")
        _claude_md(h, exe)
    except OSError:
        pass


def main() -> int:
    multiprocessing.freeze_support()
    src = source_home()
    h = Path(os.path.abspath(src or home()))
    # the children this process starts (python -m ..., sim workers, the file dialog) run with another working
    # directory and often several at once: they take this folder as given, without probing or resolving it again
    os.environ["MELEE_HOME"] = str(h)
    if src:
        os.environ["MELEE_SOURCE"] = str(h)    # a checkout: its own code and files, nothing unpacked or rewritten
    else:
        unpack(h)
        claude_files(h)
    sys.path.insert(0, str(h))
    os.environ.setdefault("MELEE_APP_DIR", str(exe_dir()))
    os.environ.setdefault("PYTHONUTF8", "1")
    argv = sys.argv[1:]
    if argv[:1] == ["--ssbm-sim-worker"]:                  # a sim worker on Windows (ssbm.sim.native.worker_command)
        sys.argv = ["ssbm.sim.worker"] + argv[1:]
        runpy.run_module("ssbm.sim.worker", run_name="__main__", alter_sys=True)
        return 0
    if argv[:1] == ["-m"] and len(argv) > 1:               # python -m module args ...
        sys.argv = [argv[1]] + argv[2:]
        runpy.run_module(argv[1], run_name="__main__", alter_sys=True)
        return 0
    if argv and argv[0].endswith(".py") and Path(argv[0]).is_file():     # python script.py args ...
        sys.argv = argv
        sys.path.insert(0, str(Path(argv[0]).resolve().parent))
        runpy.run_path(argv[0], run_name="__main__")
        return 0
    from importlib import import_module
    rc = import_module("ssbm.app.__main__").main(argv)
    terminal = argv == ["--terminal"] or not argv and os.environ.get("SSBM_APP_UI", "").lower() == "terminal"
    if terminal and sys.stdin and sys.stdin.isatty():      # the menus, started by double-click: keep the window readable
        try:
            input("Press Enter to close this window.")
        except EOFError:
            pass
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except KeyboardInterrupt:
        sys.exit(130)
    except BaseException as e:  # noqa: BLE001 - a crash must stay on screen when started by double-click
        import traceback
        traceback.print_exc()
        print(f"\nThe app stopped on an error: {type(e).__name__}: {e}")
        if len(sys.argv) == 1 and sys.stdin and sys.stdin.isatty():
            try:
                input("Press Enter to close this window.")
            except EOFError:
                pass
        sys.exit(1)
