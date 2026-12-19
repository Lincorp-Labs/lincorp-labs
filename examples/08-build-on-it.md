# Build On It

Three short scripts that use the same pieces the app does. Run them from the repo root with `python` (or `melee.exe` in place of `python`, docs/SETUP.md). For more: `docs/ARCHITECTURE.md`, the trap list in `ssbm/engine/quick.py`, and `docs/TOOLS.md` for every tool's arguments.

## An Engine Scene In Python

Place two characters, script both, read every frame. The building block behind the engine answers.

[`examples/code/01_engine_scene.py`](code/01_engine_scene.py)

```python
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
```

Output (took 3 s):

```
 6 units apart: hits for 5%   Marth's states: Wait@0 DamageN3@1
10 units apart: hits for 5%   Marth's states: Wait@0 DamageN3@1
14 units apart: misses
18 units apart: misses
```

## A Replay Statistic In Python

Read a replay set's frame cache with numpy: here, how much of each game each character spends in shield.

[`examples/code/02_replay_stats.py`](code/02_replay_stats.py)

```python
"""A replay statistic in Python: how much of each game each character spends holding shield, from a replay set's frame
cache (numpy arrays, one per field, no .slp parsing per question).

    python examples/code/02_replay_stats.py [SET]       # default: the first replay set you have

Needs a replay set (python -m ssbm.replay.corpus build --sets NAME, or the app's My games / ranked games).
"""
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ssbm.replay import corpus as C  # noqa: E402
from ssbm.scenario import CAST  # noqa: E402

name = sys.argv[1] if len(sys.argv) > 1 else C.default_set()
shield_frames, frames = defaultdict(int), defaultdict(int)
for g in C.games(name):
    for port in g.humans:
        code = g.char(port)
        st = g.post(port, "action_state")
        shield = C.isin(st, C.ids(code, "Guard", "GuardOn", "GuardSetOff", "GuardReflect"))
        shield_frames[code] += int(shield.sum())
        frames[code] += int(g.present(port).sum())

print(f"replay set {name!r}: time in shield by character")
for code in sorted(frames, key=lambda c: -frames[c]):
    if frames[code] >= 60 * 60 * 5:                      # at least five minutes of play
        print(f"  {CAST.get(code, code):<16} {100 * shield_frames[code] / frames[code]:5.1f}%   "
              f"({frames[code] / 3600:.0f} minutes)")
```

Output (took 1 s):

```
replay set 'ranked/MARTH_master-master': time in shield by character
  Marth              3.6%   (155 minutes)
  Fox                3.3%   (54 minutes)
  Falco              3.1%   (22 minutes)
  Sheik              3.8%   (14 minutes)
  Peach              3.7%   (11 minutes)
  Jigglypuff         4.8%   (10 minutes)
  Ice Climbers       8.4%   (8 minutes)
  Captain Falcon     3.2%   (5 minutes)
  Young Link         3.7%   (5 minutes)
```

## The Tools From Python

The same tools the app and Claude Code use, called from a script, JSON in and JSON out.

[`examples/code/03_tools_from_python.py`](code/03_tools_from_python.py)

```python
"""The tools from Python: the functions behind the app and the MCP server (`python -m ssbm.mcp list` names them all),
called with a dict of arguments; each returns plain JSON-able data.

    python examples/code/03_tools_from_python.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ssbm.mcp import tools  # noqa: E402

fair = tools.call("frame_data", {"char": "Ms", "move": "forward air"})
md, lag = fair["move_data"], fair["landing"]["lag"]
print("Marth's forward air")
print("  first active frame:", md["first_active"])
for h in md["hitboxes"]:
    print(f"  hitbox: {h['damage']:.0f}% on frames {h['frames']}, angle {h['angle']}, base {h['bkb']}, growth {h['kbg']}")
print("  landing lag:", lag["lag"], "frames; auto-cancel windows:", fair["landing"]["landing_map"]["auto_cancel"])

print()
print("Fox's state for shield stun:", tools.call("states", {"char": "Fx", "query": "GuardSetOff"})["states"])
```

Output (took 1 s):

```
Marth's forward air
  first active frame: 4
  hitbox: 10% on frames [[4, 7]], angle 361, base 30, growth 70
  hitbox: 13% on frames [[4, 7]], angle 67, base 42, growth 70
  landing lag: 15 frames; auto-cancel windows: [[27, 33]]

Fox's state for shield stun: {'181': 'GuardSetOff'}
```
