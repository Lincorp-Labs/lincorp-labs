"""Import every module of the ssbm package, as the CI does: a syntax error, a missing name at import time or an import
of a module that is not in this repository fails here before it fails for a user.

    python scripts/ci/imports.py

Needs the decomp in external/melee-decomp (several modules parse it at import: python -m ssbm.doctor setup fetches
it). No disc image, no engine. Skipped: the __main__ modules (they run a command) and ssbm/engine/felk_worker.py (it
runs inside Dolphin).
"""
from __future__ import annotations

import importlib
import pkgutil
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> int:
    import ssbm
    bad, n = [], 0
    for m in pkgutil.walk_packages(ssbm.__path__, "ssbm."):
        if m.name.endswith(".__main__") or m.name == "ssbm.engine.felk_worker":
            continue
        n += 1
        try:
            importlib.import_module(m.name)
        except Exception:  # noqa: BLE001 - every failure is listed
            bad.append((m.name, traceback.format_exc(limit=3)))
    for name, tb in bad:
        print(f"FAIL {name}\n{tb}")
    print(f"{n} modules imported, {len(bad)} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
