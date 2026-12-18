"""A victim recovering offstage: end states, the tumble plans after a hit, and running them as engine step programs.

Shared by the recovery library (ssbm.analysis.recovery_lib: uncontested up-B paths) and the edgeguard runner
(ssbm.analysis.edgeguard). First written inside a one-off edgeguard study (2026-11-09) and checked there cell for
cell against a per-frame Python version (192 of 192 identical) and against stored results (240 of 240).

End states (Stage.end_conditions, worker stop groups; Stage.classify for a trace row):
  dead   a Dead* motion (past a blast zone)
  ledge  a Cliff* motion (CliffCatch: the ledge grabbed)
  stage  grounded on the main floor (any x between the two ledges, +-0.5)

Tumble (ftCo_DamageFall, ft_80084DB0 / ftCo_DamageFall_IASA): full air drift and fast fall; specials, the double jump,
air dodge and aerials; a stick flick wiggles out to Fall: the opponent can wiggle or jump out of tumble. The victim tries plans() from the first actionable frame (hitstun 0) and a DI survives if any gets back.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

from ..config import DATA
from ..engine import layout as L
from ..engine.pad import stick

UPB_DELAYS = (0, 4, 8, 12, 18, 24, 32, 42)
JUMP_DELAYS = (0, 6, 12, 20)
DODGE_DELAYS = (0, 8, 16, 24)
HITSTUN = 0x2340          # f32 hitstun frames left in a damage state (ssbm.engine.trace "hitstun")


@dataclass(frozen=True)
class Stage:
    """A stage's main floor, ledges and blast zones (data/gt/stages, derived)."""
    file: str
    left: float
    right: float
    blast: dict
    ledge_y: float = 0.0          # the main ledges' height (Yoshi's -3.5, Fountain's 0.62; 0 on FD / BF / PS)

    def ledge_x(self, side: str) -> float:
        return self.right if side == "right" else self.left

    def toward(self, side: str) -> float:
        """Stick x toward the stage for a victim off that side."""
        return -1.0 if side == "right" else 1.0

    def end_conditions(self, vp: int, ids: dict) -> list:
        """Worker stop groups (any one) for the end states, on the fighter at vp."""
        mo, air, px = vp + L.fighter_offset("motion_id"), vp + L.fighter_offset("ground_or_air"), vp + L.fighter_offset("cur_pos")
        return [[["s32", mo, "in", ids["Dead"]]], [["s32", mo, "in", ids["Cliff"]]],
                [["s32", air, "eq", 0], ["f32", px, "ge", self.left - 0.5], ["f32", px, "le", self.right + 0.5]]]

    def classify(self, motion_name: str, airborne: int, x: float) -> str | None:
        if motion_name.startswith("Dead"):
            return "dead"
        if motion_name.startswith("Cliff"):
            return "ledge"
        if airborne == 0 and self.left - 0.5 <= x <= self.right + 0.5:
            return "stage"
        return None


@lru_cache(maxsize=None)
def stage(file: str = "GrNLa.dat") -> Stage:
    d = json.loads((DATA / "gt" / "stages" / f"{file.removesuffix('.dat')}.json").read_text(encoding="utf-8"))["derived"]
    # the main ledges: the outermost per side (Pokemon Stadium lists inner floor ledges and a platform's too; a dict
    # by side kept the last one, -70 for its left ledge instead of -87.75); as ssbm.engine.apply.main_ledge
    left = min((e for e in d["ledges"] if e["side"] == "left"), key=lambda e: e["x"])
    right = max((e for e in d["ledges"] if e["side"] == "right"), key=lambda e: e["x"])
    return Stage(file, left["x"], right["x"], d["blast_zone"], right["y"])


STAGE_FILES = {"FD": "GrNLa.dat", "BF": "GrNBa.dat", "YS": "GrSt.dat", "DL": "GrOp.dat", "FOD": "GrIz.dat",
               "PS": "GrPs.dat"}
MAX_JUMPS = {"Pr": 6, "Kb": 6}    # x1968_jumpsUsed limit (the ground jump counts): Jigglypuff and Kirby jump 5 times in the air


def stage_file(name: str | None) -> str:
    """'BF' / 'fod' / 'GrNBa.dat' -> the stage file (default Final Destination)."""
    if not name:
        return "GrNLa.dat"
    n = str(name)
    return STAGE_FILES.get(n.upper(), n if n.endswith(".dat") else n + ".dat")


@lru_cache(maxsize=None)
def motion_ids(code: str) -> dict[str, list[int]]:
    """{"Damage": [...], "Dead": [...], "Cliff": [...]} motion ids of a character, by name prefix."""
    from ..replay.convert import motion_names, roster
    names = motion_names(next(r.kind for r in roster() if r.code == code))
    short = {i: n.split("_MS_")[-1] for i, n in names.items()}
    return {pre: [i for i, n in short.items() if n.startswith(pre)] for pre in ("Damage", "Dead", "Cliff")}


def plans_for(code: str, jumps_used: int) -> list[tuple[str, str, int]]:
    """The plans for this character: a multi-jumper (Jigglypuff, Kirby) has no up-B recovery (Sing is not one), so
    hers are midair jumps toward the stage one after another from d frames of drift, then the air dodge; the others
    plans() (up-B first)."""
    mx = MAX_JUMPS.get(code)
    if not mx:
        return plans(jumps_used < 2)
    out = [(f"jumps after {d}", "jumps", d) for d in JUMP_DELAYS] if jumps_used < mx else []
    return out + [(f"air dodge after {d}", "dodge", d) for d in DODGE_DELAYS]


def plans(jumps_left: bool) -> list[tuple[str, str, int]]:
    """(name, kind, delay) in the order tried: up-B after d frames of drift, a double jump (when one is left), an air
    dodge toward the stage. The first is the immediate up-B (the one-press model's answer)."""
    out = [(f"up-B after {d}", "upb", d) for d in UPB_DELAYS]
    if jumps_left:
        out += [(f"jump after {d}", "jump", d) for d in JUMP_DELAYS]
    out += [(f"air dodge after {d}", "dodge", d) for d in DODGE_DELAYS]
    return out


def plan_steps(kind: str, d: int, horizon: int, vy_addr: int, toward: float) -> list[dict]:
    """A plan's inputs as a worker step program, from the first actionable frame: drift toward the stage d frames,
    then up-B (held up and in), a double jump (up-B at its peak), or an air dodge up and in."""
    drift = [{"pad": stick(toward, 0), "frames": d}] if d else []
    upb = [{"pad": {"B": True, **stick(0, 1)}, "frames": 1}, {"pad": stick(0.6 * toward, 0.8), "frames": horizon}]
    if kind == "upb":
        return drift + upb
    if kind == "jumps":
        # each midair jump pressed with the stick neutral (a multi-jumper's jump with the stick back turns her
        # around), drifted in toward the stage until she falls again, five times (presses past the last jump do nothing)
        jump = [{"pad": {"X": True}, "frames": 1},
                {"pad": stick(toward, 0), "until": [["f32", vy_addr, "le", 0.0]], "max": 25}]
        return drift + jump * 5 + [{"pad": stick(toward, 0), "frames": horizon}]
    if kind == "jump":
        return drift + [{"pad": {"X": True, **stick(toward, 0)}, "frames": 1},
                        {"pad": stick(toward, 0), "until": [["f32", vy_addr, "le", 0.0]], "max": 25}] + upb
    return drift + [{"pad": {"R": True, "TriggerRight": 1.0, **stick(0.71 * toward, 0.71)}, "frames": 1},
                    {"pad": stick(toward, 0), "frames": horizon}]


def after_hit(eng, slot: str, victim_slot: int, vp: int, code: str, pre_pad: dict, di: dict, st: Stage, side: str,
              horizon: int = 320, other: int | None = None, other_steps: list | None = None,
              prefix: list | None = None, watch: list | None = None) -> dict:
    """From the saved state `slot`: the victim holds pre_pad until hit, di through hitlag, nothing through hitstun,
    then each plan from the first actionable frame (one engine run per plan, the plans sharing that head through a
    fork probe on fork backends). other / other_steps: the other fighter's program in the same runs (the attacker
    pressing its move, when the hit has not happened yet at `slot`). prefix: the victim's steps before pre_pad (e.g. the
    up-B press frame of a library recovery). watch: extra trace ops whose values at the end are returned as "watch"
    (e.g. the attacker's percent: was it hit first).

    Returns {"end", "frames", "plan" (the first that got back, None if none), "immediate" (the immediate up-B's end),
    "plans_tried", "jumps_after_hit"}; end "no hit" when the victim was never hit (then "outcome": where it ended)."""
    from ..engine.pool import FORK_BACKENDS
    ids = motion_ids(code)
    mo, hl = vp + L.fighter_offset("motion_id"), vp + L.fighter_offset("x195c_hitlag_frames")
    air, px = vp + L.fighter_offset("ground_or_air"), vp + L.fighter_offset("cur_pos")
    vy, ju = vp + L.fighter_offset("self_vel") + 4, vp + L.fighter_offset("x1968_jumpsUsed")
    toward = st.toward(side)
    hit = [["f32", hl, "gt", 0.0], ["s32", mo, "in", ids["Damage"]]]
    if isinstance(pre_pad, list):
        # per-frame pads (a recovery replayed frame by frame: a Jigglypuff library entry): runs of one pad, each
        # until the hit or its length, as prefix steps (a hit ends the run it lands in and every later one on the
        # same frame, so the DI step takes over as with one held pad; no hit: they run out and the neutral pad waits)
        runs = []
        for pd in pre_pad:
            if runs and runs[-1]["pad"] == pd:
                runs[-1]["max"] += 1
            else:
                runs.append({"pad": pd, "until": hit, "max": 1})
        prefix, pre_pad = list(prefix or []) + runs, {}
    head = list(prefix or []) + [
            {"pad": pre_pad, "until": hit},
            {"pad": di, "until": [["f32", hl, "le", 0.0]]},
            {"pad": {}, "until": [["f32", vp + HITSTUN, "le", 0.0]]}]
    stop = st.end_conditions(vp, ids)
    ops = [("s32", mo), ("s32", air), ("f32", px), ("f32", px + 4), ("u8", ju)] + list(watch or [])
    npre = len(prefix or [])
    eng.load(slot)
    jumps = eng.mem([("u8", ju)])[0]
    forked = getattr(eng, "backend", "dolphin") in FORK_BACKENDS
    kept, tried, best, first = False, {}, None, None
    names = _names(code)
    try:
        for name, kind, d in plans_for(code, jumps):
            fork = None
            if forked and kept:
                fork = {"load": "_act"}
            else:
                eng.load(slot)
                if forked:
                    fork = {"probe": [{"slot": "_act", "port": victim_slot, "steps": head, "keep": "always"}]}
            steps = {victim_slot: head + plan_steps(kind, d, horizon, vy, toward)}
            if other is not None and other_steps:
                steps[other] = other_steps
            rows = eng.run([], trace=ops, every=1 << 20, n=horizon, steps=steps, stop=stop, fork=fork)
            if fork and "probe" in fork:
                kept = bool(eng.last_fork["_act"]["kept"])
            ended = eng.last_steps[str(victim_slot)][npre:]
            j, m, a, x, y = rows[-1][:5]                # row: [j, motion, airborne, x, y, jumps, *watch]
            seen = rows[-1][6:]
            e = st.classify(names.get(m, str(m)), a, x) or "unknown"
            if not ended:
                return {"end": "no hit", "outcome": e, "frames": j, "watch": seen}
            if len(ended) < 3:
                return {"end": e, "frames": j, "jumps_after_hit": jumps, "plan": None, "immediate": e, "watch": seen}
            tried[name] = e
            if first is None:
                first, first_seen = e, seen
            if e in ("ledge", "stage"):
                best = (name, j)
                break
    finally:
        if kept:
            eng.call("drop", slots=["_act"])
    if best:
        return {"end": tried[best[0]], "frames": best[1], "jumps_after_hit": jumps, "plan": best[0], "immediate": first,
                "plans_tried": len(tried), "watch": first_seen}
    return {"end": first, "frames": None, "jumps_after_hit": jumps, "plan": None, "immediate": first,
            "plans_tried": len(tried), "watch": first_seen}


@lru_cache(maxsize=None)
def _names(code: str) -> dict[int, str]:
    # the one table that resolves clones (ssbm.gt.live.motion_names): the converter's has no own states for Falco, Roy,
    # Ganondorf, Pichu, Young Link and Dr. Mario, so a Falco recovery never showed its SpecialAirHi (no launch frame)
    from ..replay.corpus import state_names
    return state_names(code)
