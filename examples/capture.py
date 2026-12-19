"""Regenerate the example pages from catalog.json: every question is asked through the app, every code example is run,
and the real answers are written into the pages, so nothing here is made up or out of date.

    python examples/capture.py                 # all of them (a few minutes on the sim; more on Dolphin)
    python examples/capture.py --only 03       # the groups whose id starts with 03
    python examples/capture.py --code-only     # only the Python examples

Writes examples/<group id>.md, examples/08-build-on-it.md and the index in examples/README.md (between the index
markers). Questions run as `python -m ssbm.app ask "..."` with no keyboard, so a question that would stop to ask
something (measure a character first, fetch replays) is captured as far as it got: set up what it needs and run again.
Machine paths in the output are replaced (the repo root, your home folder, your disc image).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

CODE_PAGE = "08-build-on-it"
TIMEOUT = 1800


def sanitize(text: str) -> str:
    subs = []
    try:
        from ssbm import config
        iso = config.iso_path()
        if iso:
            subs.append((str(Path(iso)), "<your disc image>"))
            subs.append((Path(iso).as_posix(), "<your disc image>"))
    except Exception:  # noqa: BLE001 - no disc image configured: nothing to hide
        pass
    for p, name in ((ROOT, "."), (Path.home(), "~")):
        subs += [(str(p), name), (p.as_posix(), name)]
    for a, b in subs:
        text = text.replace(a, b)
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    return text.rstrip() + "\n"


def run(args: list[str]) -> tuple[str, float]:
    t = time.time()
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "SSBM_ENGINE_VISIBLE": "0"}
    r = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=TIMEOUT, env=env)
    out = r.stdout + (("\n" + r.stderr) if r.returncode and r.stderr.strip() else "")
    return sanitize(out), time.time() - t


def took(s: float) -> str:
    return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min"


HOW = """Ask any of these in the app's Ask box (`python -m ssbm.app`), from a shell with `python -m ssbm.app ask "..."`
(`melee.exe ask "..."` without Python), or in Claude Code opened in this folder. Your own words work too: the first
line of every answer says how the question was read. The answers below are real output, captured with
`python examples/capture.py` (Lincorp Labs {version}, {engine}); your PC gives the same numbers from the same setup.
"""


def group_page(g: dict, version: str, engine: str) -> str:
    lines = [f"# {g['title']}", "", g["intro"], "", HOW.format(version=version, engine=engine)]
    for it in g["items"]:
        print(f"  {it['q']}", flush=True)
        out, secs = run(["-m", "ssbm.app", "ask", it["q"]])
        lines += [f"## \"{it['q']}\"", "", it["why"], "", f"Needs: {it['needs']}. Took {took(secs)} here.", "",
                  "```", out.strip("\n").rstrip(), "```", "", f"Try next: {it['next']}", ""]
    return "\n".join(lines)


def code_page(items: list[dict]) -> str:
    lines = ["# Build On It", "",
             "Three short scripts that use the same pieces the app does. Run them from the repo root with `python` "
             "(or `melee.exe` in place of `python`, docs/SETUP.md). For more: `docs/ARCHITECTURE.md`, the trap list "
             "in `ssbm/engine/quick.py`, and `docs/TOOLS.md` for every tool's arguments.", ""]
    for it in items:
        print(f"  {it['file']}", flush=True)
        src = (HERE / it["file"]).read_text(encoding="utf-8").rstrip()
        out, secs = run([str(HERE / it["file"])])
        lines += [f"## {it['title']}", "", it["why"], "", f"[`examples/{it['file']}`]({it['file']})", "",
                  "```python", src, "```", "", f"Output (took {took(secs)}):", "", "```", out.rstrip(), "```", ""]
    return "\n".join(lines)


def index(cat: dict) -> str:
    rows = ["| Group | Questions |", "| --- | --- |"]
    for g in cat["groups"]:
        qs = "; ".join(f"\"{it['q']}\"" for it in g["items"])
        rows.append(f"| [{g['title']}]({g['id']}.md) | {qs} |")
    rows.append(f"| [Build On It]({CODE_PAGE}.md) | " + "; ".join(c["title"] for c in cat["code"]) + " |")
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="group id prefix")
    ap.add_argument("--code-only", action="store_true")
    a = ap.parse_args()
    cat = json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))
    from ssbm.app import VERSION
    from ssbm.engine.sim import backend_default
    engine = {"sim": "on the sim", "dolphin": "on Dolphin"}.get(backend_default(), backend_default())
    if not a.code_only:
        for g in cat["groups"]:
            if a.only and not g["id"].startswith(a.only):
                continue
            print(g["title"], flush=True)
            (HERE / f"{g['id']}.md").write_text(group_page(g, VERSION, engine), encoding="utf-8")
    if a.code_only or not a.only or CODE_PAGE.startswith(a.only):
        print("Build On It", flush=True)
        (HERE / f"{CODE_PAGE}.md").write_text(code_page(cat["code"]), encoding="utf-8")
    readme = HERE / "README.md"
    text = readme.read_text(encoding="utf-8")
    start, end = "<!-- index -->", "<!-- /index -->"
    if start in text and end in text:
        text = text[:text.index(start) + len(start)] + "\n" + index(cat) + "\n" + text[text.index(end):]
        readme.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
