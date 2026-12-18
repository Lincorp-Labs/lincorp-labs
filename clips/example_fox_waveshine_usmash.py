"""Example: Fox waveshine into up smash on Samus at 100%, Final Destination.

Shine on program frame 15, jump on the first frame the shine can be jump cancelled (past the hitlag), airdodge forward
at about -18 degrees on the first airborne frame, then up smash on the first frame it comes out (C-stick up, pulsed
until the AttackHi4 state starts). Samus stands and does nothing (no DI). Copy this file to start a clip of your own:
`python -m ssbm.clips render example_fox_waveshine_usmash` (Dolphin, needs Pillow: pip install -e .[clips]).
"""
from ssbm.engine.pool import MS

WD = {"L": True, "TriggerLeft": 1.0, "StickX": 0.95, "StickY": -0.31}     # the longest wavedash angle

SPEC = {
    "stage": "GrNLa.dat",
    "players": [
        {"port": 1, "character": "Fx", "costume": 0, "x": 0.0, "y": 0.0, "facing": 1, "percent": 0, "state": {"preset": "standing"}},
        {"port": 2, "character": "Ss", "costume": 0, "x": 9.0, "y": 0.0, "facing": -1, "percent": 100, "state": {"preset": "standing"}},
    ],
    "programs": {
        0: [{"pad": {}, "frames": 15},
            {"pad": {"B": True, "StickY": -1.0}, "frames": 1},   # shine
            {"pads": [{"X": True}, {}], "until": [("self", "motion", "eq", MS["ftCo_MS_KneeBend"])], "max": 30},  # jump cancel
            {"pad": {}, "until": [("self", "airborne", "eq", 1)], "max": 10},
            {"pad": WD, "frames": 1},                            # wavedash forward
            {"pads": [{"CStickY": 1.0}, {}], "until": [("self", "motion", "eq", MS["ftCo_MS_AttackHi4"])], "max": 40},
            {"pad": {}, "frames": 150}],
        1: [{"pad": {}, "frames": 300}],
    },
    "frames": 200,
    "range": [8, 190],
    "hold_ms": 1200,                            # every other frame at 480 px (the defaults) keeps the GIF small
    "frame_counter": True,
}


def check(rows):
    """Passes when the up smash came out; the message traces Fox's states and Samus's percent."""
    me = [r["p0"] for r in rows]
    ss = [r["p1"] for r in rows]
    seq = []
    for j, f in enumerate(me):
        if not seq or seq[-1][1] != f["motion"]:
            seq.append((j, f["motion"]))
    usm = next((j for j, f in enumerate(me) if f["motion"] == MS["ftCo_MS_AttackHi4"]), None)
    hits = sorted({round(f["percent"], 1) for f in ss})
    return usm is not None, f"fox {seq[:10]} | usmash row {usm} | samus % {hits}"
