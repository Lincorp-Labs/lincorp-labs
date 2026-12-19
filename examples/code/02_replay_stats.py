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
