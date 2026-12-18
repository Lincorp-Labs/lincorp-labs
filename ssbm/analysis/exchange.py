"""One exchange in the engine: attacker move X against defender response Y, over spacings (and aerial timings), with
the frame advantage and which of the defender's options actually punish. Behind the MCP tool `exchange`
(ssbm/analysis/mcp_exchange.py); every "how does X go against Y who shields / crouch cancels / stands" question.

Why: each of these questions (Fox up tilt on Sheik's shield, Peach float dair on shield and against crouch cancel,
crouch cancel vs hyperfloat nair / bair, Falco aerial > shine on shield) used to need a new script. This is that script
once, on the sim (melee-sim-light, ~1 ms a run), built from proven pieces: shield_safety's move and out-of-shield
programs and its advantage measure, crouch / ASDI defences, Peach's float inputs, and the rule that a fighter can act
when trying the action changes what it does (never the 0x2218 bit).

Geometry (as shield_safety): Final Destination unless told, defender at x 0 facing -x, attacker at x -d facing it (bair:
facing away), d = centres apart when the attacker starts (for floats: when the jump starts).

Per variant (spacing x timing x response x percent), all on the engine:
  baseline   attacker does the move then nothing (an aerial L-cancels / float-cancels as asked), defender holds its
             response: the hits (each entry into hitlag), shielded / poked / hit, grounded or launched, knockback.
  a_free     the attacker's first frame with shield (held) or a jump (mashed, both frame parities) after the move:
             the first row where that run's motion differs from the baseline's.
  d_free     the defender's first jump (mashed, both parities, from the first hit; and from the last hit when the move
             hits more than once): first row differing from the baseline.
  adv        d_free (after the last hit) - a_free: positive = the attacker acts first (shield_safety's measure).
  options    for the attacker's best timing at each spacing: each defender option pressed on its earliest accepted frame
             (tried frame by frame around d_free: the first press that changes the defender's motion on its own frame),
             against every attacker answer (shield, jump either parity, and the follow-up `then` if given). punish = the
             defender hits or grabs the attacker first against every answer.
  then       the attacker's follow-up pressed on its earliest accepted frame: whether it hits the held response and the
             gap (frames the defender was free before it arrived; <= 0 = a true blockstring).

    python -m ssbm.analysis.exchange '{"attacker":"Fx","defender":"Sk","move":"up tilt"}'
"""
from __future__ import annotations

import atexit
import json
import sys
import threading
import time

from .. import scenario as scn
from ..config import DATA
from ..engine.pad import stick
from ..engine.pool import CAPTURED, GROUND_ACTIONABLE, GUARD, MS, SHIELD, EnginePool, Program, cond, split, trace_ops

H = 220                                     # frames per run, at most
TRACE = ["motion", "x", "y", "airborne", "percent", "hitlag"]   # what the readers use (fewer fields: faster)
AIR_ATTACK = sorted({MS[n] for n in MS if n.startswith("ftCo_MS_AttackAir")})
LAUNCH = {MS[n] for n in MS if n.startswith(("ftCo_MS_DamageFly", "ftCo_MS_DamageFall"))}
REFLECT = MS["ftCo_MS_GuardReflect"]
X, DOWN = {"X": True}, {"StickY": -1.0}
STAGES = {"FD": "GrNLa.dat", "BF": "GrNBa.dat", "YS": "GrSt.dat", "DL": "GrOp.dat", "FOD": "GrIz.dat", "PS": "GrPs.dat"}
NAMES = {"neutral air": "nair", "forward air": "fair", "back air": "bair", "up air": "uair", "down air": "dair",
         "ftilt": "forward tilt", "utilt": "up tilt", "uptilt": "up tilt", "dtilt": "down tilt", "fsmash": "forward smash",
         "usmash": "up smash", "upsmash": "up smash", "dsmash": "down smash", "da": "dash attack",
         "shine": "down special", "neutral b": "neutral special", "side b": "side special", "up b": "up special",
         "down b": "down special", "laser": "neutral special", "jab1": "jab"}
AERIALS = ("nair", "fair", "bair", "uair", "dair")
FLOATS = ("hyperfloat", "float0", "subfloat", "fhfloat")
HOWS = ("ground", "sh", "fh") + FLOATS
# the defender's responses: preset, the pad held, and pads during the first hit's hitlag (ASDI / SDI / DI)
RESPONSES = {
    "shield": {"preset": "shield", "hold": SHIELD},
    "powershield": {"preset": "standing", "hold": {"R": True}},
    "cc": {"preset": "crouch", "hold": DOWN},                                   # crouch cancel + ASDI down + DI down
    "stand": {"preset": "standing", "hold": {}},
    "asdi": {"preset": "standing", "pre": {}, "lag": [DOWN], "hold": DOWN},     # standing, down from the hit on
    "sdi_away": {"preset": "standing", "pre": {}, "lag": [{"StickX": 1.0}, {}], "hold": {}},
    "sdi_in": {"preset": "standing", "pre": {}, "lag": [{"StickX": -1.0}, {}], "hold": {}},
    "di_away": {"preset": "standing", "pre": {}, "lag": [{"StickX": 1.0}], "hold": {}},
    "di_in": {"preset": "standing", "pre": {}, "lag": [{"StickX": -1.0}], "hold": {}},
}
BEST_DI = ("stand", "asdi", "sdi_away", "sdi_in", "di_away", "di_in")
SHIELDS = ("shield", "powershield")
# the attacker's answers once the move is over: an option punishes only if it beats every one (and the follow-up)
ALTS = ("shield", "jump a", "jump b", "jab a", "jab b", "spot dodge")


def norm_move(m: str) -> str:
    m = str(m).strip().lower().replace("-", " ")
    return NAMES.get(m, m)


# ---- the attacker's programs -------------------------------------------------------------------------------------
def ground_moves(attacker: str) -> dict[str, list[dict]]:
    from .shield_safety import GROUND
    out = dict(GROUND)
    out.update({"grab": [{"pad": {"Z": True}, "frames": 1}],
                "dash grab": [{"pad": stick(1.0, 0.0), "frames": 4}, {"pad": {**stick(1.0, 0.0), "Z": True}, "frames": 1}],
                "down special": [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}],
                "neutral special": [{"pad": {"B": True}, "frames": 1}],
                "up special": [{"pad": {"B": True, "StickY": 1.0}, "frames": 1}],
                "side special": [{"pad": {"B": True, "StickX": 1.0}, "frames": 1}]})
    return out


def flip(steps: list[dict], facing: int) -> list[dict]:
    """Ground-move steps written for facing +x, for a fighter facing `facing`."""
    if facing == 1:
        return steps
    out = []
    for s in steps:
        s = dict(s)
        s["pad"] = {k: (-v if k in ("StickX", "CStickX") else v) for k, v in s.get("pad", {}).items()}
        out.append(s)
    return out


def air_pad(move: str, facing: int) -> dict:
    """An aerial's pad in world terms (fair / bair by the fighter's facing; shield_safety does bair facing away)."""
    return {"nair": {"A": True}, "uair": {"CStickY": 1.0}, "dair": {"CStickY": -1.0},
            "fair": {"CStickX": float(facing)}, "bair": {"CStickX": float(-facing)},
            "neutral special": {"B": True}, "down special": {"B": True, "StickY": -1.0},
            "side special": {"B": True, "StickX": float(facing)}, "up special": {"B": True, "StickY": 1.0}}[move]


def drift_pad(drift: str) -> dict:
    return {"toward": {"StickX": 1.0}, "back": {"StickX": -1.0}}.get(drift or "none", {})


def air_move(move: str, facing: int, hop: str, k: int, ff: bool, drift: str, floor_y: float = 0.0) -> list[dict]:
    """Short / full hop, the aerial k frames after leaving the ground, fast fall at the apex (or at once when the aerial
    comes after it), then wait until about to land in the aerial (shield_safety.aerial_steps generalised)."""
    dp = drift_pad(drift)
    up = [cond("self", "airborne", "eq", 1)]
    st = ([{"pad": X, "frames": 1}, {"pad": {}, "until": up, "max": 15}] if hop == "sh"
          else [{"pad": X, "until": up, "max": 15}])
    if k:
        st.append({"pad": dp, "frames": k})
    st.append({"pad": air_pad(move, facing), "frames": 1})
    if ff:
        st += [{"pad": dp, "until": [cond("self", "vy", "le", 0.0)], "max": 60}, {"pad": {**dp, **DOWN}, "frames": 1}]
    st.append({"pad": dp, "until_any": [[cond("self", "y", "le", floor_y + 4.0), cond("self", "motion", "in", AIR_ATTACK)],
                                        [cond("self", "airborne", "eq", 0)]], "max": 90})
    return st


def float_move(mode: str, move: str, facing: int, k: int, ff: bool, drift: str) -> list[dict]:
    """Peach's float aerials (rel 0 = the jump press, the aerial on rel 7 + k), jump held until
    the hit, let go in the attacker's hitlag (the earliest float cancel that keeps the hit) and, with ff, a fast-fall
    flick on its last frame. Toward = +x."""
    if mode == "hyperfloat":
        st = [{"pad": X, "frames": 1}, {"pad": {}, "frames": 4}, {"pad": {**X, "StickX": 1.0}, "frames": 1},
              {"pad": {**X, **stick(0.7, -0.7)}, "frames": 1}] + ([{"pad": {**X, "StickX": 1.0}, "frames": k}] if k else [])
    else:
        if mode == "float0":       # second press on takeoff (rel 5): the double jump floats at once, 0.0
            st = [{"pad": {**X, **DOWN}, "frames": 1}, {"pad": DOWN, "frames": 4}, {"pad": {**X, **DOWN}, "frames": 2}]
        elif mode == "subfloat":   # second press on rel 4: short-hop float at 1.60
            st = [{"pad": {**X, **DOWN}, "frames": 1}, {"pad": DOWN, "frames": 3}, {"pad": {**X, **DOWN}, "frames": 3}]
        else:                      # full hop held, stick down: float at 2.20
            st = [{"pad": {**X, **DOWN}, "frames": 7}]
        st += [{"pad": X, "frames": k}] if k else []
    dp = drift_pad(drift)
    st += [{"pad": {**X, **air_pad(move, facing)}, "frames": 1},
           {"pad": {**X, **dp}, "until": [cond("self", "hitlag", "gt", 0.0)], "max": 40},
           {"pad": dp, "until": [cond("self", "hitlag", "le", 1.0)], "max": 30}]
    if ff:      # the stick down from the last hitlag frame to the landing (a single-frame flick there does not take)
        st.append({"pad": {**dp, **DOWN}, "until": [cond("self", "airborne", "eq", 0)], "max": 60})
    return st


class Variant:
    def __init__(self, d: float, k: int | None, facing: int, steps: list[dict], kind: str, lc: bool):
        self.d, self.k, self.facing, self.steps, self.kind, self.lc = d, k, facing, steps, kind, lc
        # the aerial's press step (its end row = the press frame): the first step whose pad carries the aerial
        self.press_idx = next((i for i, st in enumerate(steps) if any(b in st.get("pad", {}) for b in ("A", "B", "CStickX", "CStickY"))), None)


def a_steps(v: Variant, alt: str, then: list[dict] | None = None, w: int = 0) -> tuple[list[dict], int]:
    """The attacker's program: the move, then `alt` (idle | shield | jump a | jump b | then). Returns (steps, index of
    the step after which a `then` press's wait starts)."""
    land = {"pad": {}, "until": [cond("self", "airborne", "eq", 0)], "max": 120}
    pre = ([{"pad": SHIELD, "frames": 1}] if v.kind == "air" and v.lc else []) + ([land] if v.kind != "ground" else [])
    st = list(v.steps)
    if alt == "shield":
        tail = ([{"pad": SHIELD, "frames": H}] if v.kind == "ground" or (v.kind == "air" and v.lc)
                else [land, {"pad": SHIELD, "frames": H}])
    elif alt in ("jump a", "jump b"):
        tail = pre + [{"pads": [X, {}] if alt == "jump a" else [{}, X], "frames": H}]
    elif alt in ("jab a", "jab b"):
        tail = pre + [{"pads": [{"A": True}, {}] if alt == "jab a" else [{}, {"A": True}], "frames": H}]
    elif alt == "spot dodge":
        tail = pre + [{"pad": {**SHIELD, "StickY": -1.0}, "frames": H}]
    elif alt == "then":
        tail = pre + ([{"pad": {}, "frames": w}] if w else []) + flip(then, v.facing) + [{"pad": {}, "frames": H}]
    else:
        tail = pre + [{"pad": {}, "frames": H}]
    return st + tail, len(st) + len(pre) - 1


# ---- the defender's programs -------------------------------------------------------------------------------------
def d_steps(resp: str, press_at: int | None = None, tail: list[dict] | None = None, w: int = 0,
            mash: str | None = None) -> tuple[list[dict], int]:
    """The defender holding its response; then, from `w` frames after the first hit (after its hitlag for the
    responses with hitlag pads), an option `tail` or a mashed jump (parity "a" | "b"). Returns (steps, index of the
    step the wait counts from)."""
    R = RESPONSES[resp]
    hold = R["hold"]
    st = []
    if resp == "powershield":
        st += ([{"pad": {}, "frames": press_at}] if press_at else []) + [{"pad": {"R": True}, "frames": 1}]
    st.append({"pad": R.get("pre", hold), "until": [cond("self", "hitlag", "gt", 0.0)], "max": H})
    if R.get("lag"):
        st.append({"pads": R["lag"], "until": [cond("self", "hitlag", "le", 0.0)], "max": 60})
    idx = len(st) - 1
    wait = [{"pad": hold, "frames": w}] if w > 0 else []
    if mash:
        j = {**hold, **X}
        st += wait + [{"pads": [j, hold] if mash == "a" else [hold, j], "frames": H}]
    elif tail is not None:
        st += wait + tail + [{"pad": {}, "frames": H}]
    else:
        st.append({"pad": hold, "frames": H})
    return st, idx


def lead(option: str) -> int:
    """Frames from an option's first input to the frame it must change the defender's motion (a shield drop's stick
    is eased down for 4 frames first, a shield tilt that changes nothing)."""
    return 4 if option.startswith("shield drop") else 0


def options(resp: str, defender: str, on_platform: bool = False) -> dict[str, list[dict]]:
    """The defender's options (it faces -x, the attacker is at -x). Out of shield: shield_safety.oos_options (13 + jump
    shine for spacies) plus spot dodge and roll away; on the ground (crouch cancel, standing, DI): tilts, smashes, grab,
    jump aerials, up-B, shine."""
    if resp in SHIELDS:
        from .shield_safety import oos_options
        out = {k: v[2:-1] for k, v in oos_options(defender).items()}
        out["spot dodge"] = [{"pad": {**SHIELD, "StickY": -1.0}, "frames": 1}]
        out["roll away"] = [{"pad": {**SHIELD, "StickX": 1.0}, "frames": 1}]
        if on_platform:
            # shield drop through the platform (ssbm.engine.quick.oos "drop": the stick eased down, -0.3 for 4 frames then
            # -0.7, UCF's shield drop in the default codes; snapped down it is a spot dodge), then an aerial as soon as
            # airborne (world terms: it faces -x, toward the attacker)
            drop = [{"pad": {**SHIELD, "StickY": -0.3}, "frames": 4}, {"pad": {**SHIELD, "StickY": -0.7}, "frames": 1},
                    {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15}]
            for nm, pad in (("nair", {"A": True}), ("fair", {"CStickX": -1.0}), ("bair", {"CStickX": 1.0}),
                            ("uair", {"CStickY": 1.0}), ("dair", {"CStickY": -1.0})):
                out[f"shield drop, {nm}"] = drop + [{"pad": pad, "frames": 1}]
            if defender == "Pr":
                out["shield drop, rest"] = drop + [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
            elif defender in ("Fx", "Fc"):
                out["shield drop, shine"] = drop + [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
        if defender == "Pr":      # no up-B out of shield (Sing); Rest and Pound out of a jump, Rest out of a shield drop
            out.pop("jc up-B", None)
            jmp = [{"pad": {**SHIELD, "X": True}, "frames": 1}, {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15}]
            out["jump rest"] = jmp + [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
            out["jump pound"] = jmp + [{"pad": {"B": True, "StickX": -1.0}, "frames": 1}]
            out["drop shield, rest"] = [{"pad": {}, "frames": 1},
                                        {"pad": {}, "until": [cond("self", "motion", "in", sorted(GROUND_ACTIONABLE))], "max": 30},
                                        {"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
        return out
    t = -1.0

    def air(pad):
        return [{"pad": X, "frames": 1}, {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15},
                {"pad": pad, "frames": 1}]
    out = {"jab": [{"pad": {"A": True}, "frames": 1}],
           "down tilt": [{"pad": {**stick(0.0, -0.5), "A": True}, "frames": 1}],
           "up tilt": [{"pad": {**stick(0.0, 0.5), "A": True}, "frames": 1}],
           "forward tilt": [{"pad": {**stick(0.5 * t, 0.0), "A": True}, "frames": 1}],
           "down smash": [{"pad": {"CStickY": -1.0}, "frames": 1}],
           "up smash": [{"pad": {"CStickY": 1.0}, "frames": 1}],
           "forward smash": [{"pad": {"CStickX": t}, "frames": 1}],
           "grab": [{"pad": {"Z": True}, "frames": 1}],
           "jump nair": air({"A": True}), "jump fair": air({"CStickX": t}), "jump bair": air({"CStickX": -t}),
           "jump uair": air({"CStickY": 1.0}),
           "up-B": [{"pad": {"B": True, "StickY": 1.0}, "frames": 1}]}
    if defender in ("Fx", "Fc"):
        out["shine"] = [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
    if defender == "Pr":
        out.pop("up-B")
        out["rest"] = [{"pad": {"B": True, "StickY": -1.0}, "frames": 1}]
        out["pound"] = [{"pad": {"B": True, "StickX": t}, "frames": 1}]
    return out


# ---- engines ------------------------------------------------------------------------------------------------------
_POOLS: dict = {}
_LOCK = threading.Lock()


def _scenario(a: str, d: str, stage: str, dist: float, facing: int, preset: str, pct: float,
              x0: float = 0.0, y0: float = 0.0) -> dict:
    return scn.normalize({"name": f"exchange {a} vs {d}", "stage": stage, "players": [
        {"port": 1, "character": a, "x": x0 - dist, "y": y0, "facing": facing, "percent": 0, "state": {"preset": "standing"}},
        {"port": 2, "character": d, "x": x0, "y": y0, "facing": -1, "percent": pct, "state": {"preset": preset}}]})


def spot(stage_dat: str, platform: str | None, x: float | None) -> tuple[float, float, dict | None]:
    """Where the defender stands: the stage centre (or x), or a platform's centre ('left' | 'right' | 'top'), from the
    engine-measured world lines of ssbm.analysis.stagegeo (FoD at its start heights, held there; PS its base layout)."""
    if not platform:
        return (float(x) if x is not None else 0.0), 0.0, None
    from .stagegeo import FLOOR, geometry
    key = {v: k for k, v in STAGES.items()}.get(stage_dat, stage_dat)
    key = {"FOD": "FoD"}.get(key, key)
    if key == "FoD":
        # the Applier places from the stage file's static collision, where FoD's platforms are moving joints (local
        # lines at y 1.125): a placement there lands on the main floor
        raise ValueError("FoD platforms: not placeable (moving joints; ssbm.engine.apply places from static collision); "
                         "FoD's main stage works")
    lines = geometry().get(key)
    if lines is None:
        raise ValueError(f"no stage geometry for {stage_dat}")
    pl = [{"x0": min(l[3], l[5]), "x1": max(l[3], l[5]), "y": l[4]} for l in lines
          if int(l[0]) == FLOOR and abs(l[4] - l[6]) < 0.01 and l[4] > 5 and abs(l[5] - l[3]) >= 10]
    if not pl:
        raise ValueError(f"{key} has no platform")
    top = max(pl, key=lambda q: q["y"])
    if sum(1 for q in pl if q["y"] > top["y"] - 3) > 1:        # no single highest (Pokemon Stadium): no top platform
        top = None
    side = [q for q in pl if q is not top]
    if platform == "top" and top is None:
        raise ValueError(f"{key} has no top platform")
    pick = {"top": top, "left": min(side, key=lambda q: q["x0"]), "right": max(side, key=lambda q: q["x1"])}.get(platform)
    if pick is None:
        raise ValueError("platform: left | right | top")
    cx = (pick["x0"] + pick["x1"]) / 2 if x is None else float(x)
    return round(cx, 3), round(pick["y"], 3), {k: round(v, 2) for k, v in pick.items()}


class Bench:
    """A pool of sim engines for one pair and stage, its roots (spacing x facing x preset x percent) made on demand."""

    def __init__(self, a: str, d: str, stage: str, backend: str, workers: int):
        self.a, self.d, self.stage = a, d, stage
        hold = None
        if stage == "GrIz.dat":      # FoD's side platforms held at their start heights (else they move on RNG timing)
            from .stagecond import fod
            hold = fod()
        self.pool = EnginePool(_scenario(a, d, stage, 10.0, 1, "standing", 0), workers, backend=backend,
                               stage_hold=hold).__enter__()
        eng = self.pool.engines[0]
        fp1 = eng.fighter_ptrs()[1]
        from ..engine import layout as L
        self.ops = trace_ops(eng, [0, 1], TRACE) + [("f32", fp1 + L.fighter_offset("shield_health")),
                                             ("f32", fp1 + L.fighter_offset("x18d8") + 8)]
        self.roots: set = set()

    def root(self, dist: float, facing: int, preset: str, pct: float, x0: float = 0.0, y0: float = 0.0) -> str:
        name = f"x{dist:g}f{facing}{preset}p{pct:g}at{x0:g},{y0:g}"
        if name not in self.roots:
            self.pool.add_scenario_root(name, _scenario(self.a, self.d, self.stage, dist, facing, preset, pct, x0, y0))
            self.roots.add(name)
        return name

    def trim(self) -> None:
        """Drop the kept roots once there are many: between calls only. (Until 2026-12-18 root() itself dropped them
        all at 400, in the middle of a call that had already handed out roots: the engine then met a name it no
        longer held, a KeyError on about every third call of a kept bench.)"""
        if len(self.roots) > 400:
            for r in self.roots:
                self.pool.drop_root(r)
            self.roots.clear()

    def run(self, jobs: list[tuple], horizon: int = H) -> dict:
        """jobs [(key, root, att_steps, def_steps[, horizon])] -> key -> (att rows, def rows, extras rows, step_ends).
        Every engine takes the next job whatever its root (EnginePool.run takes one root a call, which left engines
        idle on the small per-spacing batches)."""
        import queue
        from ..engine.pool import branch_inputs
        q: queue.Queue = queue.Queue()
        for j in jobs:
            q.put(j)
        out: dict = {}
        errs: list = []

        def work(eng):
            fps = self.pool.fps[id(eng)]
            while not errs:
                try:
                    key, root, ast, dst, *hz = q.get_nowait()
                except queue.Empty:
                    return
                try:
                    n = int(hz[0]) if hz else horizon
                    eng.load(root)
                    progs = {0: Program("a", "a", {}, steps=ast), 1: Program("d", "d", {}, steps=dst)}
                    inputs, steps = branch_inputs(fps, progs, n)
                    rows = eng.run(inputs, trace=self.ops, steps=steps or None, n=n)
                    a, d = split(rows, 2, TRACE)
                    out[key] = (a, d, [r[-2:] for r in rows], eng.last_steps or {})
                except BaseException as e:  # noqa: BLE001 - raised below
                    errs.append(e)
        ths = [threading.Thread(target=work, args=(e,)) for e in self.pool.engines]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        if errs:
            raise errs[0]
        return out

    def close(self):
        try:
            self.pool.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


def bench(a: str, d: str, stage: str, backend: str, workers: int) -> Bench:
    k = (a, d, stage, backend)
    with _LOCK:
        if k not in _POOLS:
            # one pool alive at a time (3 engines; engine_scene's own makes 4): another pair or stage replaces it
            for other in list(_POOLS):
                _POOLS.pop(other).close()
            _POOLS[k] = Bench(a, d, stage, backend, workers)
        return _POOLS[k]


@atexit.register
def close_all() -> None:
    for b in _POOLS.values():
        b.close()
    _POOLS.clear()


# ---- readers -------------------------------------------------------------------------------------------------------
def hit_edges(rows: list[dict]) -> list[int]:
    return [i for i in range(len(rows)) if rows[i]["hitlag"] > 0 and (i == 0 or rows[i - 1]["hitlag"] <= 0)]


def first_diff(rows: list[dict], base: list[dict], after: int) -> int | None:
    return next((i for i in range(after + 1, min(len(rows), len(base))) if rows[i]["motion"] != base[i]["motion"]), None)


def got(rows: list[dict], i: int) -> bool:
    return rows[i]["percent"] > rows[i - 1]["percent"] + 0.01 or (rows[i]["motion"] in CAPTURED and rows[i - 1]["motion"] not in CAPTURED)


def race(a: list[dict], d: list[dict], start: int, span: int = 70) -> str:
    """Who is hit (or grabbed) first from row `start`: 'defender wins' = the attacker is hit first."""
    end = min(len(a), start + span)
    ah = next((i for i in range(max(1, start), end) if got(a, i)), None)
    dh = next((i for i in range(max(1, start), end) if got(d, i)), None)
    if ah is None and dh is None:
        return "none"
    if dh is None or (ah is not None and ah < dh):
        return "wins"
    if ah is None or dh < ah:
        return "loses"
    return "trade"


def _ends(se: dict, port: str) -> list:
    return se.get(port) or []


# ---- the exchange --------------------------------------------------------------------------------------------------
def exchange(attacker: str, defender: str, move: str, how: str | None = None, timing=None, fastfall: bool = True,
             lcancel: bool = True, drift: str = "none", then: str | None = None, responses=None, spacing=None,
             percent=None, stage: str = "FD", backend: str = "sim", workers: int = 3, option_list=None,
             demo: bool = True, platform: str | None = None, x: float | None = None) -> dict:
    t0 = time.time()
    move = norm_move(move)
    gm = ground_moves(attacker)
    if how is None:
        how = "sh" if move in AERIALS else "ground"
    if how not in HOWS:
        raise ValueError(f"how: one of {HOWS}")
    if how in FLOATS and attacker != "Pe":
        raise ValueError(f"{how} is Peach's float; attacker is {attacker}")
    if how == "ground" and move not in gm:
        raise ValueError(f"no grounded move {move!r}; have {sorted(gm)} (aerials: how sh|fh|{'|'.join(FLOATS)})")
    if how != "ground" and move not in AERIALS + ("neutral special", "down special", "side special", "up special"):
        raise ValueError(f"{move!r} is not an aerial")
    then_steps = None
    if then:
        tn = norm_move(then)
        if tn not in gm:
            raise ValueError(f"then: a grounded move, one of {sorted(gm)}")
        then_steps = gm[tn]
    responses = [responses] if isinstance(responses, str) else list(responses or ["shield"])
    for r in responses:
        if r not in RESPONSES and r != "best_di":
            raise ValueError(f"response {r!r}: one of {list(RESPONSES) + ['best_di']}")
    pcts = [percent] if isinstance(percent, (int, float)) else [float(p) for p in (percent or [0])]
    stage_dat = STAGES.get(stage.upper(), stage)
    x0, y0, plat = spot(stage_dat, platform, x)
    facing = -1 if move == "bair" and how != "ground" else 1

    # spacings and timings
    if spacing is None:
        spacing = (list(range(2, 33, 2)) if how == "ground" else list(range(0, 29, 2)) if how in ("sh", "fh")
                   else list(range(4, 41, 2)))
    elif isinstance(spacing, str):
        lo, hi, *stp = [float(x) for x in spacing.split(":")]
        st_ = stp[0] if stp else 2.0
        spacing = [round(lo + i * st_, 3) for i in range(int((hi - lo) / st_ + 1e-9) + 1)]
    elif isinstance(spacing, (int, float)):
        spacing = [spacing]
    spacing = [float(s) for s in spacing]
    labels = None
    if how == "ground":
        timings = [None]
    else:
        if isinstance(timing, (int, float)):
            timings = [int(timing)]
        elif isinstance(timing, list):
            timings = [int(t) for t in timing]
        else:
            labels = {timing} if isinstance(timing, str) and timing not in ("all", "any") else None
            timings = [0, 2, 4, 6] if how in FLOATS else list(range(0, 40))

    def variant(d, k):
        if how == "ground":
            return Variant(d, None, 1, flip(gm[move], 1), "ground", lcancel)
        if how in FLOATS:
            return Variant(d, k, facing, float_move(how, move, facing, k, fastfall, drift), "float", lcancel)
        return Variant(d, k, facing, air_move(move, facing, how, k, fastfall, drift, y0), "air", lcancel)

    b = bench(attacker, defender, stage_dat, backend, workers)
    b.trim()
    sub = {r: (list(BEST_DI) if r == "best_di" else [r]) for r in responses}
    resp_all = sorted({x for v in sub.values() for x in v})
    cells = []          # (resp, pct, d, k)
    for r in resp_all:
        for p in (pcts[:1] if r in SHIELDS else pcts):
            for d in spacing:
                for k in timings:
                    cells.append((r, p, d, k))
    V = {c: variant(c[2], c[3]) for c in cells}
    rootof = {c: b.root(c[2], V[c].facing, RESPONSES[c[0]]["preset"], c[1], x0, y0) for c in cells}

    # powershield: the press timing (first hit of the plain-shield run, then presses around it, the first that takes no
    # shield damage: shield_safety.shield_modes)
    press = {}
    ps = [c for c in cells if c[0] == "powershield"]
    if ps:
        sroot = {c: b.root(c[2], V[c].facing, "standing", c[1], x0, y0) for c in ps}
        # the standing defender holding R from frame 0 gives when the move meets a shield
        res = b.run([((c, "probe"), sroot[c], a_steps(V[c], "idle")[0], [{"pad": {"R": True}, "frames": H}]) for c in ps])
        jobs = []
        for c in ps:
            a, d, ex, se = res[(c, "probe")]
            e = hit_edges(d)
            if not e:
                continue
            for off in (2, 1, 3, 4, 0, -1, -2, -3, -4, -5, -6):
                pa = e[0] - off - 1
                if pa >= 0:
                    jobs.append(((c, off), sroot[c], a_steps(V[c], "idle")[0], d_steps("powershield", press_at=pa)[0]))
        res = b.run(jobs)
        for c in ps:
            for off in (2, 1, 3, 4, 0, -1, -2, -3, -4, -5, -6):
                r = res.get((c, off))
                if not r:
                    continue
                a, d, ex, se = r
                e = hit_edges(d)
                if e and e[0] >= 1 and ex[e[0] - 1][0] - ex[min(len(ex) - 1, e[0] + 1)][0] < 0.5 and \
                        any(d[i]["motion"] == REFLECT for i in range(max(0, e[0] - 8), e[0] + 1)):
                    press[c] = max(0, e[0] - off - 1)
                    break
    cells = [c for c in cells if c[0] != "powershield" or c in press]

    def dprog(c, **kw):
        return d_steps(c[0], press_at=press.get(c), **kw)

    tp = {"setup": round(time.time() - t0, 1)}
    # 1. baseline
    base_h = 130 if how == "ground" else 170
    res = b.run([((c, "base"), rootof[c], a_steps(V[c], "idle")[0], dprog(c)[0], base_h) for c in cells])
    info = {}
    for c in cells:
        a, d, ex, se = res[(c, "base")]
        if abs(d[0]["y"] - y0) > 1.5:      # (x may move: fighters placed overlapping push apart)
            raise RuntimeError(f"the defender was placed at ({d[0]['x']:.1f}, {d[0]['y']:.1f}), not ({x0}, {y0}): no floor there")
        if abs(a[0]["y"] - y0) > 1.5:
            info[c] = {"result": "attacker off the platform"}
            continue
        e = hit_edges(d)
        if V[c].kind == "air" and move in AERIALS and not any(x["motion"] in AIR_ATTACK for x in a):
            continue                                            # the input came after landing: a ground move
        if V[c].kind == "air" and V[c].press_idx is not None:
            ends = _ends(se, "0")
            pr = ends[V[c].press_idx] if len(ends) > V[c].press_idx else None
            up = next((i for i, x in enumerate(a) if x["airborne"]), None)
            if pr is None or up is None or pr >= len(a) or a[pr]["y"] < y0 - 1.0 or                     any(not a[i]["airborne"] for i in range(up, min(pr + 1, len(a)))):
                continue                                        # pressed after landing, or below the floor it left
        if V[c].kind == "air" and move in AERIALS:              # an aerial that ended before its hit: not this move
            if e and a[e[0]]["motion"] not in AIR_ATTACK and not any(a[i]["motion"] in AIR_ATTACK for i in range(max(0, e[0] - 2), e[0] + 1)):
                e = []
        if not e:
            info[c] = {"result": "whiff"}
            continue
        p_rise = [i for i in e if d[min(len(d) - 1, i + 1)]["percent"] > d[max(0, i - 1)]["percent"] + 0.01]
        r = {"hits": len(e), "first": e[0], "last": e[-1], "y": round(a[e[0]]["y"], 2)}
        if c[0] in SHIELDS:
            if p_rise:
                r["result"] = f"poke (hit {e.index(p_rise[0]) + 1})" if len(e) > 1 else "poke"
            else:
                r["result"] = "powershielded" if c[0] == "powershield" else "shielded"
        else:
            launched = any(x["motion"] in LAUNCH for x in d[e[0]:e[0] + 45])
            r["result"] = "launched" if launched else "grounded"
            end = next((i for i in range(e[0], len(d)) if d[i]["hitlag"] <= 0), e[0])
            r["kb"] = round(ex[min(len(ex) - 1, end)][1], 1)
            r["damage"] = round(max(x["percent"] for x in d[:e[0] + 60]) - d[0]["percent"], 1)
        r["_pre_end"] = _ends(se, "1")[dprog(c)[1]] if len(_ends(se, "1")) > dprog(c)[1] else None
        if V[c].kind != "ground" and V[c].k is not None:
            # the aerial's press row and the attacker's vertical motion there (rising / apex / falling)
            ai = V[c].press_idx
            ends = _ends(se, "0")
            if 0 <= ai < len(ends) and ends[ai] + 2 < len(a):
                pr = ends[ai]
                dy = a[pr + 1]["y"] - a[pr - 1]["y"] if pr >= 1 else 0
                r["when"] = "float" if V[c].kind == "float" else ("rising" if dy > 0.4 else "falling" if dy < -0.4 else "apex")
        info[c] = r
    if labels:
        for c in list(info):
            if info[c].get("when") and info[c]["when"] not in labels:
                info.pop(c)
    hit = [c for c in info if info[c]["result"] not in ("whiff", "attacker off the platform")]

    tp["baseline"] = round(time.time() - t0, 1)
    # 2. free frames
    jobs = []
    for c in hit:
        hz = min(base_h, info[c]["last"] + 70)
        for alt in ("shield", "jump a", "jump b"):
            jobs.append(((c, alt), rootof[c], a_steps(V[c], alt)[0], dprog(c)[0], hz))
        for m in ("a", "b"):
            jobs.append(((c, "m" + m), rootof[c], a_steps(V[c], "idle")[0], dprog(c, mash=m)[0], hz))
            if info[c]["hits"] > 1 and info[c]["_pre_end"] is not None:
                w = info[c]["last"] - info[c]["_pre_end"]
                jobs.append(((c, "L" + m), rootof[c], a_steps(V[c], "idle")[0], dprog(c, mash=m, w=max(0, w))[0], hz))
    res2 = b.run(jobs)
    for c in hit:
        a0, d0 = res[(c, "base")][:2]
        r = info[c]
        af = [first_diff(res2[(c, alt)][0], a0, r["first"]) for alt in ("shield", "jump a", "jump b")]
        af = [x for x in af if x is not None]
        r["a_free"] = min(af) if af else None
        df = [first_diff(res2[(c, "m" + m)][1], d0, r["first"]) for m in "ab"]
        df = [x for x in df if x is not None]
        r["d_free_first"] = min(df) if df else None
        if r["hits"] > 1 and (c, "La") in res2:
            dl = [first_diff(res2[(c, "L" + m)][1], d0, r["last"]) for m in "ab"]
            dl = [x for x in dl if x is not None]
            r["d_free"] = min(dl) if dl else None
        else:
            r["d_free"] = r["d_free_first"]
        if r["d_free"] is not None and r["a_free"] is not None:
            r["adv"] = r["d_free"] - r["a_free"]
        if r["hits"] > 1 and r["d_free_first"] is not None and r["d_free_first"] < r["last"]:
            r["escape_between_hits"] = True
        at = r["a_free"] if r.get("a_free") is not None and r["a_free"] < len(a0) else len(a0) - 1
        if a0[at]["x"] > d0[at]["x"]:            # the attacker started on the defender's left: now behind him
            r["crossed_up"] = True

    tp["free"] = round(time.time() - t0, 1)
    # 3. per (response, percent, spacing): the attacker's best timing
    best = {}
    for c in hit:
        key = (c[0], c[1], c[2])
        r = info[c]
        score = (r.get("adv") is not None, r.get("adv") if r.get("adv") is not None else -999,
                 -(c[3] or 0))
        if key not in best or score > best[key][0]:
            best[key] = (score, c)
    chosen = [v[1] for v in best.values()]
    # best_di: the options only for the defender's best standing DI per (percent, spacing), unless asked for directly
    asked = {r for r in responses if r != "best_di"}
    if "best_di" in responses:
        keep, top = [c for c in chosen if c[0] in asked], {}
        for c in chosen:
            if c[0] in BEST_DI:
                adv = info[c].get("adv")
                sc = (-(adv if adv is not None else 99),)
                if (c[1], c[2]) not in top or sc > top[(c[1], c[2])][0]:
                    top[(c[1], c[2])] = (sc, c)
        chosen = keep + [v[1] for v in top.values() if v[1] not in keep]

    # 4. the follow-up's earliest press, and what it does to the held response
    alts = list(ALTS) + (["then"] if then_steps else [])
    then_w = {}
    if then_steps:
        jobs = []
        for c in chosen:
            st, idx = a_steps(V[c], "then", then_steps, 0)
            jobs.append(((c, "tprobe"), rootof[c], st, dprog(c)[0]))
        rp = b.run(jobs)
        jobs = []
        for c in chosen:
            st, idx = a_steps(V[c], "then", then_steps, 0)
            ends = _ends(rp[(c, "tprobe")][3], "0")
            pe = ends[idx] if len(ends) > idx else None
            info[c]["_then_pre"] = pe
            if pe is None or info[c].get("a_free") is None:
                continue
            w0 = info[c]["a_free"] - pe - 1
            for w in range(max(0, w0 - 3), w0 + 6):
                jobs.append(((c, "t", w), rootof[c], a_steps(V[c], "then", then_steps, w)[0], dprog(c)[0], pe + w + 70))
        rt = b.run(jobs)
        for c in chosen:
            a0 = res[(c, "base")][0]
            pe = info[c].get("_then_pre")
            for w in sorted(k[2] for k in rt if k[0] == c):
                a, d = rt[(c, "t", w)][:2]
                pr = pe + w + 1
                if pr < len(a) and a[pr]["motion"] != a0[pr]["motion"]:
                    then_w[c] = w
                    r = info[c]
                    e2 = [i for i in hit_edges(d) if i > r["last"]]
                    if e2:
                        body = d[min(len(d) - 1, e2[0] + 1)]["percent"] > d[e2[0] - 1]["percent"] + 0.01
                        r["then"] = {"result": "hits" if body or c[0] not in SHIELDS else "shielded", "at": e2[0],
                                     # frames the defender was already free when it arrived (<= 0: a true blockstring)
                                     "gap": e2[0] - r["d_free"] if r.get("d_free") is not None else None}
                    else:
                        r["then"] = {"result": "whiffs"}
                    break

    tp["then"] = round(time.time() - t0, 1)
    # 5. the defender's options at their earliest frame, against each attacker answer
    opt_all = None
    searches = []
    plan = {}
    for c in chosen:
        r = info[c]
        if r.get("d_free") is None or r.get("_pre_end") is None:
            continue
        opts = options(c[0], defender, on_platform=plat is not None)
        if option_list:
            opts = {k: v for k, v in opts.items() if k in option_list}
        opt_all = list(opts)
        moments = [("first", r["d_free_first"])] if r.get("escape_between_hits") else []
        moments.append(("after", r["d_free"]))
        plan[c] = (opts, moments)
        for mom, df in moments:
            w0 = df - r["_pre_end"] - 1
            for o, tl in opts.items():
                searches.append((c, mom, o, tl, w0 - lead(o)))
    # the earliest press of each option: the first that changes the defender's motion on its own frame (rows only to
    # there), first the frames around its first jump, then later ones for what was not taken yet
    found = {}
    for lo, hi in ((-1, 1), (2, 8), (-4, -2)):
        jobs = []
        for c, mom, o, tl, w0 in searches:
            if (c, mom, o) in found:
                continue
            for w in range(max(0, w0 + lo), w0 + hi + 1):
                pr = info[c]["_pre_end"] + w + 1
                jobs.append(((c, mom, o, w), rootof[c], a_steps(V[c], "idle")[0], dprog(c, tail=tl, w=w)[0],
                             pr + lead(o) + 2))
        rs = b.run(jobs)
        for c, mom, o, tl, w0 in searches:
            if (c, mom, o) in found:
                continue
            d0 = res[(c, "base")][1]
            for w in sorted(k[3] for k in rs if k[:3] == (c, mom, o)):
                d = rs[(c, mom, o, w)][1]
                pr = info[c]["_pre_end"] + w + 1
                q = pr + lead(o)
                if q < len(d) and d[q]["motion"] != d0[q]["motion"] and all(
                        d[i]["motion"] == d0[i]["motion"] for i in range(pr, q)):
                    found[(c, mom, o)] = (w, pr)
                    break
    jobs = []
    for (c, mom, o), (w, pr) in found.items():
        tl = plan[c][0][o]
        for alt in alts:
            jobs.append(((c, mom, o, alt), rootof[c], a_steps(V[c], alt, then_steps, then_w.get(c, 0))[0],
                         dprog(c, tail=tl, w=w)[0], pr + 72))
    ro = b.run(jobs)
    for c, (opts, moments) in plan.items():
        r = info[c]
        for mom, df in moments:
            pun, part = [], {}
            for o in opts:
                if (c, mom, o) not in found:
                    continue
                pr = found[(c, mom, o)][1]
                out = {alt: race(*ro[(c, mom, o, alt)][:2], start=pr) for alt in alts
                       if not (alt == "then" and c not in then_w)}
                if out and all(v == "wins" for v in out.values()):
                    pun.append(o)
                elif any(v == "wins" for v in out.values()):
                    part[o] = "wins vs " + ", ".join(k for k, v in out.items() if v == "wins")
            r["punish" if mom == "after" else "punish_between_hits"] = pun
            if mom == "after":
                r["_partial"] = part
                r["_opt_w"] = {o: found[(c, mom, o)][0] for o in opts if (c, mom, o) in found}
    secs = round(time.time() - t0, 1)
    tp["options"] = secs
    return {"cells": cells, "info": info, "chosen": chosen, "V": V, "press": press, "then_w": then_w,
            "alts": alts, "options": opt_all, "seconds": secs, "how": how, "move": move, "sub": sub, "pcts": pcts,
            "spacing": spacing, "timed": how != "ground" and len(timings) > 1, "stage": stage, "facing": facing,
            "then_steps": then_steps, "plan": plan, "phases": tp, "x0": x0, "y0": y0,
            "platform": plat}


if __name__ == "__main__":
    from .mcp_exchange import exchange as tool_fn
    print(json.dumps(tool_fn(**json.loads(sys.argv[1])), indent=1))
