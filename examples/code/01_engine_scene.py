"""An engine scene in Python: Fox shines a standing Marth from a few distances; which ones hit, and for how much.

    python examples/code/01_engine_scene.py        # (melee.exe examples/code/01_engine_scene.py without Python)

Needs an engine (the sim, or Dolphin). ssbm/engine/quick.py's docstring lists the inputs that are easy to get wrong.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ssbm.engine.quick import Scene, got_hit, hold, seq  # noqa: E402

SHINE = {"B": True, "StickY": -1.0}             # down + B: Fox's down special

with Scene("Fx", "Ms", stage="FD") as s:          # p1 = Fox, p2 = Marth, on Final Destination
    for gap in (6, 10, 14, 18):
        key = s.place(p1=dict(x=-gap / 2), p2=dict(x=gap / 2, percent=30))
        rows = s.run(key, p1=[hold(SHINE, 1), hold({}, 40)], p2=[hold({}, 41)], n=40)
        hits = got_hit(rows, "p2")
        if hits:
            f = hits[0]
            dmg = rows[f]["p2"]["percent"] - rows[0]["p2"]["percent"]
            print(f"{gap:>2} units apart: hits for {dmg:.0f}%   Marth's states: {seq(rows[:f + 12], 'p2')}")
        else:
            print(f"{gap:>2} units apart: misses")
