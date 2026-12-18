"""Frozen stage conditions (decided 2026-11-11: stage layouts that change with RNG are tested as fixed conditions in
isolation: Fountain of Dreams' platforms at given heights, Dream Land's Whispy blowing a given way; Yoshi's Randall
and Shy Guys are not considered). Pokemon Stadium's transformations (2026-12-11): stadium("grass") holds one form,
on Dolphin only (ssbm.engine.stadium; the sim is built as Frozen Stadium).

A condition is held through the sim's own Slippi replay stage-event path (hook msl_hook_stage_hold, worker op
"stagehold"): with a stream enabled the stage applies the last published value every frame (FoD: the platform's
height, its joint and collision; Dream Land: Whispy's wind, 0 none / 1 left / 2 right), while its own machine keeps
only timers and RNG. EnginePool(stage_hold=...) holds it from the match start, so every scenario and branch runs
under it. Measured 2026-11-11 (sim, Fox dropped onto each side platform): held heights stay put from frame 0 to
3600; unheld, they start at surfaces 16.13 (left) / 22.13 (right) on both engines and then move on RNG timing.

FoD heights are given as the platform's top surface y; the stage's own value is h = (y - 1.125) / 0.75 (measured:
held h 30 -> surface 23.63, h 5 -> 4.88; the start heights are h 20 left, 28 right). "sunk" = below the stage.

    from ssbm.analysis import stagecond
    stagecond.fod(left=16.13, right="sunk")   # -> a stage_hold dict for EnginePool / scenario["stage_hold"]
    stagecond.dreamland("left")
    stagecond.PRESETS                          # named conditions
"""
from __future__ import annotations

FOD_SCALE, FOD_BASE = 0.75, 1.125
FOD_START = {"left": 16.13, "right": 22.13}
# the platforms' natural resting range, measured 2026-11-11 (two one-hour sim matches, seeds 1 and 2, heights read
# while a platform waits: msl_hook_fod_platforms): surface 12.38 (internal 15) to 27.38 (internal 35), most often
# ~20 (its home height, where it also returns after resurfacing); sunk 15-21% of the time
FOD_LOW, FOD_HOME, FOD_HIGH = 12.38, 20.0, 27.38


def _fod_h(y) -> float:
    if y == "sunk":
        return -1.0
    return (float(y) - FOD_BASE) / FOD_SCALE


def fod(left="start", right="start") -> dict:
    """Both side platforms held: surface y, "start" (where a match begins) or "sunk"."""
    lv = FOD_START["left"] if left == "start" else left
    rv = FOD_START["right"] if right == "start" else right
    return {"streams": 1, "fod": [_fod_h(rv), _fod_h(lv)], "fod_mask": 3}    # Slippi's order: 0 right, 1 left


def dreamland(wind: str = "none") -> dict:
    return {"streams": 2, "whispy": {"none": 0, "left": 1, "right": 2}[wind]}


def stadium(form: str) -> dict:
    """Pokemon Stadium held in one transformation: fire, grass, rock or water (Dolphin pools only)."""
    from ..engine.stadium import FORMS
    if form not in FORMS:
        raise ValueError(f"Pokemon Stadium form {form!r}: one of {', '.join(FORMS)}")
    return {"ps": form}


PRESETS = {
    "FoD": {"start": fod(), "both-low": fod(FOD_LOW, FOD_LOW), "both-home": fod(FOD_HOME, FOD_HOME),
            "both-high": fod(FOD_HIGH, FOD_HIGH), "both-sunk": fod("sunk", "sunk"),
            "left-sunk": fod("sunk", FOD_HOME), "right-sunk": fod(FOD_HOME, "sunk"),
            "left-high-right-low": fod(FOD_HIGH, FOD_LOW), "left-low-right-high": fod(FOD_LOW, FOD_HIGH)},
    "DL": {"calm": dreamland("none"), "wind-left": dreamland("left"), "wind-right": dreamland("right")},
    "PS": {f: {"ps": f} for f in ("fire", "grass", "rock", "water")},
}
