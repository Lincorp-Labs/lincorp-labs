"""melee-sim-light as the engine backend (ssbm.engine.sim.SimEngine).

    python -m ssbm.sim status                # what is built, the layout map, the last check, the default backend
    python -m ssbm.sim build                 # WSL: clone upstream at the pinned commit (first time), build the library
                                             # with our patches and hooks, extract and copy the game data, dump layouts
    python -m ssbm.sim layout                # rebuild the GC <-> sim struct map (data/simlight/layout/map.json)
    python -m ssbm.sim check [--layout] [names...]   # the same cases on Dolphin and the sim, every frame compared
    python -m ssbm.sim bench [--workers 14]  # runs/s of a search-shaped branch on each backend
    python -m ssbm.sim verify TREE.json NODE [--move M] [--di D] [--backends dolphin,sim]   # replay a tree path

--native (or SSBM_SIM_NATIVE=1) with any of them: the sim built and run on Windows itself, without WSL
(ssbm.sim.native: `build --native` fetches a portable toolchain and the pinned source, builds, dumps its own layouts
into data/simlight/win; `check --native` writes data/simlight/win/check.json). Without the flag nothing changes on a
machine that has the WSL build.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

from ..config import DATA, REPO


def wsl(cmd: str) -> int:
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    from ..engine.sim import DISTRO
    return subprocess.call(["wsl.exe", "-d", DISTRO, "--", "bash", "-lc", cmd], env=env)


def status() -> int:
    """One screen for an agent picking the sim up: is it built, is the map current, did the last check pass."""
    import json
    import time
    from ..engine.sim import DEFAULT_BACKEND, backend_default
    from . import layout, native
    print(f"default backend: {backend_default()} (SSBM_ENGINE overrides; module default {DEFAULT_BACKEND})")
    if native.enabled() or native.library().exists():
        native.status()
        if native.enabled():                     # the map below is then the native build's (SSBM_SIM_LAYOUT)
            m = layout.build()
            print("layout map: " + ", ".join(f"{r} {len(v['leaves'])} paired / {len(v['unpaired'])} unpaired"
                                            for r, v in m["roots"].items()))
            return 0
    lib ="~/melee-sim-light/build/melee_core/python-release/libmelee_core.so"
    rc = wsl(f"stat -c 'library: %y %n' {lib} 2>/dev/null || echo 'library: not built (python -m ssbm.sim build)'; "
             "test -d ~/.cache/ssbm-sim/data/raw && echo \"game data: $(ls ~/.cache/ssbm-sim/data/raw | wc -l) files\" "
             "|| echo 'game data: missing (python -m ssbm.sim build)'")
    try:
        m = layout.build()
        print("layout map: " + ", ".join(f"{r} {len(v['leaves'])} paired / {len(v['unpaired'])} unpaired"
                                        for r, v in m["roots"].items()))
    except Exception as e:  # noqa: BLE001 - shown to the reader
        print(f"layout map: {e}")
    chk = DATA / "simlight" / "check.json"
    if chk.exists():
        res = json.loads(chk.read_text(encoding="utf-8"))
        bad = [k for k, v in res.items() if v.get("n_diffs")]
        age = (time.time() - chk.stat().st_mtime) / 3600
        print(f"last check ({age:.1f} h ago): {len(res) - len(bad)}/{len(res)} cases equal" + (f"; differ: {bad}" if bad else ""))
    else:
        print("last check: none (python -m ssbm.sim check)")
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.sim", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "build", "layout", "check", "bench", "verify"])
    ap.add_argument("names", nargs="*")
    ap.add_argument("--layout", action="store_true", help="check: also compare every Fighter member every frame")
    ap.add_argument("--sync-rng", action="store_true", help="check: give the sim Dolphin's RNG seed every frame")
    ap.add_argument("--workers", type=int, default=14)
    ap.add_argument("--move", default=None)
    ap.add_argument("--di", default="no DI")
    ap.add_argument("--backends", default="dolphin,sim")
    ap.add_argument("--native", action="store_true", help="the sim built and run on Windows itself (ssbm.sim.native)")
    a = ap.parse_args(argv)
    from . import native
    if a.native or native.enabled():             # this process and its workers: the native library and its layouts
        native.activate()
        if a.cmd in ("build", "layout"):
            try:
                if a.cmd == "build":
                    return native.build()
                native.dump_layouts()
                from . import layout
                probs = layout.check_annotations(layout.build())
                print("decomp fp+ annotations:", "all agree" if not probs else probs)
                return 0
            except native.NativeError as e:
                print(f"native sim: {e}", file=sys.stderr)
                return 1
    import shlex
    p = REPO.as_posix()                      # "D:/My Games/x" -> '/mnt/d/My Games/x', quoted for bash (not always C:)
    repo = shlex.quote(f"/mnt/{p[0].lower()}{p[2:]}")
    if a.cmd == "build":
        # build.sh's switch MSL_OWN_TRIG=1 (the game's own sinf / cosf everywhere, as the Windows build has them; run
        # the check after it), set on Windows: wsl.exe passes no environment, so it goes on the command line
        pre = "MSL_OWN_TRIG=1 " if os.environ.get("MSL_OWN_TRIG") == "1" else ""
        rc = wsl(f"{pre}bash {repo}/scripts/simlight/build.sh python-release")
        if not rc and not (DATA / "simlight" / "raw" / "manifest.json").exists():
            # first build here: the game files the sim loads, read from the disc image (build.sh has cloned upstream,
            # whose extractor does it; the image itself is only read)
            rc = subprocess.call([sys.executable, str(REPO / "scripts" / "simlight" / "extract.py")])
        rc = rc or wsl(f"mkdir -p ~/.cache/ssbm-sim/data && rsync -a --delete {repo}/data/simlight/raw/ ~/.cache/ssbm-sim/data/raw/")
        a.cmd = "layout" if not rc else a.cmd
        if rc:
            return rc
    if a.cmd == "layout":
        rc = wsl(f"cd {repo} && python3 ssbm/sim/layout.py dump")
        if rc:
            return rc
        from . import layout
        (layout.active_dir() / "map.json").unlink(missing_ok=True)
        m = layout.build()
        for r, v in m["roots"].items():
            print(f"{r}: {len(v['leaves'])} members paired, {len(v['unpaired'])} without a sim counterpart")
        probs = layout.check_annotations(m)
        print("decomp fp+ annotations:", "all agree" if not probs else probs)
        return 0
    if a.cmd == "check":
        from . import check
        out = native.check_file() if native.enabled() else DATA / "simlight" / "check.json"
        failed = check.main(a.names or None, a.layout, out, sync_rng=a.sync_rng)
        print(f"{'all cases match' if not failed else f'{failed} case(s) differ'}; details in {out}")
        return 1 if failed else 0
    if a.cmd == "status":
        return status()
    if a.cmd in ("verify", "bench"):
        try:                                     # both run the analysis search (ssbm.analysis): full repo only
            from . import bench, verify
        except ImportError as e:
            raise SystemExit(f"sim {a.cmd} runs the full analysis search, which this checkout does not have ({e})")
        if a.cmd == "verify":
            return verify.main(a.names[0], a.names[1], a.move, a.di, a.backends)
        return bench.main(a.workers)
    return 0


if __name__ == "__main__":
    sys.exit(main())
