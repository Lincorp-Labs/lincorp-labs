"""One-screen engine scenes for quick "what happens if" questions: place two fighters, script both, read the frames.

Why (2026-11-29): one-off engine questions each spent most of their time re-learning how Bench / Applier / Tracer /
resolve_steps fit together and writing a fresh study script. This wraps them; a scenario is ~10 lines.

    from ssbm.engine.quick import Scene, hold, until, cond, SHIELD, CAPTURED, nm, seq
    with Scene("Sk", "Fx", stage="FD") as s:                     # p1 = Sheik (slot 0), p2 = Fox (slot 1); sim backend
        k = s.place(p1=dict(x=-8, state="crouch"), p2=dict(x=8, facing=-1, percent=40))
        rows = s.run(k, p1=[hold({"StickY": -1.0}, 60)], p2=[hold({"A": True}, 1), hold({}, 40)], n=60)  # Fox jabs
        print(seq(rows, "p1"), seq(rows, "p2"))
        hit = s.first(rows, lambda r: r["p1"]["hitlag"] > 0)
        # earliest frame Sheik can grab after the hit: k frames of crouch, then Z
        best = s.earliest(lambda k_: dict(p1=[until({"StickY": -1.0}, cond("self", "hitlag", "gt", 0), max=60),
                                             hold({"StickY": -1.0}, k_), hold({"Z": True}, 1), hold({}, 40)],
                                         p2=[hold({"A": True}, 1), hold({}, 60)]),
                          lambda rows: s.first(rows, lambda r: r["p2"]["motion"] in CAPTURED) is not None, key=k)

Steps are the worker's step programs (ssbm.engine.worker_core): {"pad": {...}, "frames": n} or {"pad": ..., "until":
[cond(...), ...], "max": n}; cond(who, field, op, value) with who "self"/"other" and fields from ssbm.engine.trace.FIELDS
(motion, frame, x, y, vx, vy, airborne, percent, hitlag, hitstun, shield, jumps, hitboxes, ...). Pads: A B X Y Z L R,
StickX/StickY/CStickX/CStickY in [-1, 1] (exact in-game values: ssbm.engine.pad.stick), TriggerLeft/TriggerRight.
A fighter without a program gets no input from the first frame (a crouch preset stands up, a shield drops): hold
what the preset needs. Presets for state=: the ones the applier places (ssbm.engine.apply: standing, crouch, shield,
grabbing, airborne, jump, ledge_hang; tumble and lying on the sim, which has the game-side services they need). Any
other name of ssbm.scenario.PRESETS (dash, run, landing, teeter, ...) is refused by place() instead of being placed
as something else. Stages: FD BF YS DL FoD PS or the .dat name.

Inputs and readers that are easy to get wrong (each one has produced a wrong answer before) live here:
oos("jump" | "upb" | "grab" | "drop" | "release", then=pad, delay=d) out of a held shield, aerial(name, facing),
tilt_special(x) (a side-B the game reads as a tilt); got_hit (percent OR a grab), hit_groups (multi-hit moves and
Sheik's two-rise throws count once), in_stun, ko (our KO definition: dead while still carried by the hit; a victim
with no program drifts off and falls, which is not a KO), follow_up(rows, opener_alone_rows, who, start) (the first
extra damage over the opener alone, and whether it was true). Use them instead of hand-rolled checks; the traps:
- a jump / up-B "out of shield" pressed after letting go of R is a shield release (GuardOff), and R + B + up in one
  frame is only a jump (up-B comes on the next frame, out of jumpsquat);
- a stick snapped down from shield is a spot dodge; the shield drop needs the stick eased down;
- a side special with the stick snapped sideways is the smash version;
- a grab raises no percent; a multi-hit opener's later hits are not a follow-up; a fall-off is not a KO;
- the victim's DI is a held stick for the whole run: one stick, one DI, sweep it (9 directions) for any "true" claim;
- a recommendation from a reachable engine line is not a safe one: check what real players do from that state
  (replay_query / ranked sets) before recommending it.

Backend: sim by default (melee-sim-light, proven equal to Dolphin for what docs/SIM.md lists; launch ~seconds);
backend="dolphin" for anything SIM.md does not cover (Nana, rendering). Items and projectiles run on the sim
(SIM.md; 2026-12-01: Samus missiles, charge shot vs crouch, needles clashing with a charge shot, all equal to Dolphin). Character-specific motion
ids (specials) are >= situations.SPECIAL_MIN; name them with ssbm.replay.corpus.state_names(code).
"""
from __future__ import annotations

from typing import Callable

from .. import scenario as scn
from .pool import CAPTURED, MS, SHIELD, SPECIAL_MIN, actionable_any, cond, ms  # noqa: F401 (re-exports)
from .apply import Applier
from .gecko import MatchSpec, Slot
from .sim import launch_engine
from .trace import Tracer, first, nm, seq, write_percent  # noqa: F401 (re-exports)

STAGES = {"FD": "GrNLa.dat", "BF": "GrNBa.dat", "YS": "GrSt.dat", "DL": "GrOp.dat", "FOD": "GrIz.dat", "PS": "GrPs.dat"}
FIELDS = ["motion", "frame", "x", "y", "vx", "vy", "airborne", "percent", "hitlag", "hitstun", "shield", "jumps",
          "hitboxes", "facing"]


def hold(pad: dict, frames: int) -> dict:
    """Hold a pad state for n frames (n=1: a press)."""
    return {"pad": dict(pad), "frames": int(frames)}


def until(pad: dict, *conds: list, max: int = 120) -> dict:   # noqa: A002 (the worker's key name)
    """Hold a pad state until every condition holds (or max frames)."""
    return {"pad": dict(pad), "until": list(conds), "max": int(max)}


# ---- inputs that are easy to get wrong (each one has cost a wrong answer) --------------------------------------------
AERIAL = {"nair": {"A": True}, "uair": {"CStickY": 1.0}, "dair": {"CStickY": -1.0}}


def aerial(name: str, facing: int) -> dict:
    """The pad for an aerial; fair / bair go by the fighter's FACING (C-stick toward / away from it), not the opponent."""
    if name in AERIAL:
        return dict(AERIAL[name])
    return {"CStickX": float(facing if name == "fair" else -facing)}


def oos(kind: str, then: dict | None = None, delay: int = 0) -> list:
    """Steps out of a HELD shield (the program before it holds {"R": True}). kind:
    "jump" (R stays held on the X frame: a jump pressed after letting go of R is a shield release, GuardOff),
    "upb" (up starts the jump, B + up on the next frame: R + B + up in one frame is just a jump), "grab" (R + A), "drop" (shield drop through a platform: the stick eased down, -0.3 for 4
    frames then -0.7; snapped straight down it is a spot dodge, EscapeN), "release" (let go of R: GuardOff runs ~15
    frames before anything else comes out; `then` is pressed 3 times from frame 16 so it lands on the first free one).
    `then` (an aerial / ground move pad) follows after `delay` frames."""
    if kind == "jump":
        st = [hold({"R": True, "X": True}, 1)]
    elif kind == "upb":   # up out of shield starts the jump; up-B comes out of its first jumpsquat frame
        return [hold({"R": True, "StickY": 1.0}, 1), hold({"B": True, "StickY": 1.0}, 1)]
    elif kind == "grab":
        return [hold({"R": True, "A": True}, 1)]
    elif kind == "drop":
        st = [hold({"R": True, "StickY": -0.3}, 4), hold({"R": True, "StickY": -0.7}, 1)]
    elif kind == "release":
        return [hold({}, 16)] + ([hold(then, 1), hold({}, 1)] * 3 if then else [])
    else:
        raise ValueError(kind)
    return st + ([hold({}, delay), hold(then, 1)] if then else [])


def tilt_special(stick_x: float) -> list:
    """A side special the game must read as a TILT (Samus's homing missile, not the super missile): the stick eased to
    0.3 for 6 frames, then B at 0.5. B with the stick snapped sideways in one frame reads as a smash."""
    return [hold({"StickX": 0.3 * stick_x}, 6), hold({"B": True, "StickX": 0.5 * stick_x}, 1)]


# ---- outcome readers (rows from Scene.run; who = "p1" | "p2") --------------------------------------------------------
def _name(code_or_none, motion: int) -> str:
    from ..replay.corpus import state_names
    return str(state_names(code_or_none or "Fx").get(motion, motion))


def got_hit(rows: list[dict], who: str, start: int = 0) -> list[int]:
    """Frames where `who` takes a hit: percent rises OR a grab starts (Capture states raise no percent). Counting only
    percent missed every grab punish once."""
    out = []
    for i in range(max(1, start), len(rows)):
        a, b = rows[i - 1][who], rows[i][who]
        if b["percent"] > a["percent"] + 0.1 or (b["motion"] in CAPTURED and a["motion"] not in CAPTURED):
            out.append(i)
    return out


def hit_groups(frames: list[int], gap: int = 15) -> list[int]:
    """First frame of each separate hit: multi-hit moves (up smash, down smash, Sheik's throws land two percent rises)
    count once. Use it before calling the second rise a 'follow-up'."""
    out, prev = [], 0
    for f in frames:
        if not out or f - prev > gap:
            out.append(f)
        prev = f
    return out


def in_stun(row: dict) -> bool:
    """Still unable to act from a hit: hitlag, hitstun, or a damage / grab state other than DamageFall (tumble)."""
    n = _name(None, row["motion"])
    return row["hitlag"] > 0 or row["hitstun"] > 0 or (row["motion"] in CAPTURED) or (n.startswith(("Damage", "Thrown")) and n != "DamageFall")


def ko(rows: list[dict], who: str, start: int = 0) -> int | None:
    """The KO frame by our definition (memory: ko-definition): the victim dies while still carried by the hit, i.e.
    from the last hit to death every frame is in hitlag / hitstun / a DamageFly-type state. A victim with no program
    idles, drifts off and falls: counting any death as a KO credited 'KOs' to jabs and throws once."""
    hits = got_hit(rows, who, start)
    for i in range(max(1, start), len(rows)):
        if 0 <= rows[i][who]["motion"] <= 10:
            if not hits or hits[0] > i:
                return None
            last = max(h for h in hits if h <= i)
            return i if all(in_stun(rows[q][who]) or 0 <= rows[q][who]["motion"] <= 10 for q in range(last, i)) else None
    return None


def follow_up(rows: list[dict], base: list[dict], who: str, start: int) -> tuple[int | None, bool]:
    """The first frame `rows` deals more damage to `who` than the opener-alone run `base` (same DI), from `start` (the
    follow-up's first input), and whether the victim was still in stun then (a true combo). Comparing against the
    opener alone is what keeps the opener's own later hits from counting."""
    for i in range(max(1, start), min(len(rows), len(base))):
        if rows[i][who]["percent"] > base[i][who]["percent"] + 0.1 or (rows[i][who]["motion"] in CAPTURED and base[i][who]["motion"] not in CAPTURED):
            return i, in_stun(rows[i - 1][who])
    return None, False


class Scene:
    def __init__(self, p1: str, p2: str, stage: str = "FD", backend: str | None = None, name: str = "quick",
                 codes: str | None = None):
        # backend None: ssbm.engine.sim.backend_default (SSBM_ENGINE, else the sim where it is built, else Dolphin)
        # "PS-grass" (fire / grass / rock / water): Pokemon Stadium held in that form (ssbm.engine.stadium), Dolphin only
        self.ps_form = None
        base, _, form = stage.partition("-")
        if base.upper() == "PS" and form:
            if backend == "sim":
                raise ValueError("Pokemon Stadium transformations need backend 'dolphin' (the sim is Frozen Stadium)")
            self.ps_form, stage, backend = form.lower(), "PS", "dolphin"
        self.stage = STAGES.get(stage.upper(), stage)
        self.chars = (p1, p2)
        kw = {"codes": codes} if codes else {}
        self.eng = launch_engine(MatchSpec(self.stage, [Slot(p1), Slot(p2, color=1)]), backend, name=name,
                                 speed=0.0, video="Null", **kw)
        try:
            self.eng.wait_for_match()
            self.ps = None
            if self.ps_form:
                from . import stadium
                self.ps = stadium.transform(self.eng, self.ps_form)
            self.eng.save("match")
            self.fps = self.eng.fighter_ptrs()[:2]
        except BaseException:
            # no Scene is returned, so nothing would close its engine: it used to run on until this process exited
            self.eng.close()
            raise
        self._n = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        self.eng.close()

    def place(self, p1: dict | None = None, p2: dict | None = None, key: str | None = None) -> str:
        """Set both fighters (scenario player fields: x, y, facing, percent, jumps_used, shield, state=<preset> or
        {"action_state": "ftCo_MS_...", "frame": f}, velocity, timers, ledge) and save; returns the state key."""
        self.eng.load("match")
        players = []
        for i, (code, d) in enumerate(zip(self.chars, (p1 or {}, p2 or {}))):
            d = dict(d)
            st = d.pop("state", "standing")
            d["state"] = {"preset": st} if isinstance(st, str) else st
            d.setdefault("facing", 1 if i == 0 else -1)
            d.setdefault("x", -10.0 if i == 0 else 10.0)
            players.append({"port": i + 1, "character": code, **d})
        sc = scn.normalize({"name": "quick", "stage": self.stage, "players": players})
        rep = Applier(self.eng, sc).apply()
        # a warning is a fighter that was not placed as asked (a preset the applier has not got is "placed as
        # airborne"): running on from there answered another question than the one put
        errs = [p.get("error") for p in rep["players"] if p.get("error")] + list(rep.get("warnings") or [])
        if errs:
            raise RuntimeError(f"place: {errs}")
        self._n += 1
        key = key or f"q{self._n}"
        self.eng.save(key)
        return key

    def run(self, key: str, p1: list | None = None, p2: list | None = None, n: int = 90, fields=FIELDS,
            percent: tuple[float | None, float | None] = (None, None)) -> list[dict]:
        """Load the state, run both step programs for n frames; rows[j]["p1"|"p2"][field], j from 0."""
        from .pool import resolve_steps
        self.eng.load(key)
        for slot, pc in enumerate(percent):
            if pc is not None:
                write_percent(self.eng, slot, pc)
        steps = {}
        for slot, prog in ((0, p1), (1, p2)):
            if prog:
                steps[slot] = resolve_steps(self.fps, prog, slot, 1 - slot)
        return Tracer(self.eng, {"p1": 0, "p2": 1}, fields).run(steps=steps, n=n)

    @staticmethod
    def first(rows: list[dict], pred: Callable[[dict], bool], start: int = 0) -> int | None:
        return first(rows, pred, start)

    def earliest(self, make: Callable[[int], dict], ok: Callable[[list[dict]], bool], key: str, lo: int = 0,
                 hi: int = 40, n: int = 90, **kw) -> tuple[int | None, list[dict] | None]:
        """Smallest k in lo..hi for which ok(run(make(k))) holds; make(k) -> {"p1": steps, "p2": steps}."""
        for k in range(lo, hi + 1):
            rows = self.run(key, n=n, **make(k), **kw)
            if ok(rows):
                return k, rows
        return None, None
