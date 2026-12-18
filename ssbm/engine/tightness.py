"""How frame tight is an input: sweep an action's timing and stick angle from the first free frame and measure the
window that works, with a human difficulty read labelled by its data source.

The question it answers quickly: "how frame tight", "how hard is this input", e.g. "how tight is the JC
nair from shield after shine". An action is a few input events (a jump, then the aerial; a shield drop, then Rest), each
`gap` frames after the one before, the first `delay` frames after the first free frame. The sweep:

1. first free frame, found by trying (repo rule: never from a status bit): the smallest delay whose first event the game
   takes (its `first` states appear, e.g. KneeBend for a jump out of shield). Delays are counted from it: 0 = pressed
   on the first free frame;
2. each later event's nominal gap, found by trying too: the smallest gap at which the action comes out (its `came_out`
   states), so a jump-cancelled aerial's A lands on the first airborne frame whatever the jumpsquat;
3. one-dimensional sweeps from that anchor: delay 0..D, each gap -R..+R, a stick angle -A..+A degrees; on the sim, when
   the combinations are few, the whole grid as well (a joint window and a joint probability, no independence guess).

Success is `hit_first` (the opponent is hit or grabbed before the actor, within `within` frames of the first press: an
exchange won) or `came_out` (the move happens at all). The opponent does what the scene's program (or, from a replay,
the recording) makes him do, so "works" is against that one answer.

Difficulty read: inputs, new presses on one frame, sequenced gaps with their windows, the stick window in degrees, and
the chance a human lands it under each timing model below, every number with its data source (HUMAN). Nothing is
invented: where the repo has no measured spread (two presses meant for one frame), it says so and leaves it out.

Runners: SceneRunner (a constructed scene in engine_scene's spec format, melee-sim-light by default). A replay moment
runner lives outside the shared slice (it wraps a re-simulation fork) and speaks the same small protocol:
run(pads) -> rows [{"me": {motion, percent, x, y, hitlag?}, "opp": {...}}, ...], names_me / names_opp, wait (the pad held
before the action), demo(pads) -> how to see one run, cue_to_free(rows, free_row) -> frames from the cue (the hit) to
the first free frame, or None; optionally recorded(action) -> {"delay", "gaps", "drift"}: the player's own timing when
he did this action, tried as the anchor when nothing works at the earliest inputs (Rest wants the opponent in reach).
If nothing works at the earliest inputs and there is no such hint, the later inputs' gap is searched from the first free
frame before giving up ("retimed" in the answer).

`drift` (an action key, or the tool's argument): the main stick held sideways after the first press, e.g. Puff jumping
at him before Rest (default for her Rest out of shield); never on the first press, which out of shield would roll.

Stick values in actions are in-game normalized (-1..1, the replay's joy_x); SceneRunner converts them to the engine
pad's units (ssbm.engine.pad.stick).
"""
from __future__ import annotations

import itertools
import math
import time

# ---- human timing data (every number here is measured in this repo; the source says where) ---------------------------
HUMAN = {
    "interval_sd": {
        "consistent": 0.49, "typical": 1.03, "unit": "frames",
        "source": "ledgedash_review consistent split, ranked/SHEIK_master-master (2026-12-04): median within-game SD of "
                  "the jump -> air dodge interval (j2a), 400 player-games with 4+ ledgedashes all made at mean GALINT 5+ "
                  "(0.49) vs 2,143 poor ones (1.03); ranked/JIGGLYPUFF_master-master poor ones 0.91 (no Puff player-game "
                  "qualified as consistent). Population SD per game (4+ attempts), so slightly low."},
    "angle_sd": {
        "consistent": 4.3, "typical": 7.1, "unit": "degrees",
        "source": "same split: median within-game SD of the air dodge angle below horizontal, Sheik masters 4.3 vs "
                  "7.1 deg (Puff poor ones 3.7). A notched controller makes real angles discrete."},
    "reaction": {
        "quantiles": {0.10: 9, 0.25: 11, 0.50: 14, 0.75: 18, 0.90: 21}, "unit": "frames from the cue (the hit)",
        "source": "reactive out-of-shield presses in public replays 2018-2021, hit -> "
                  "first press p10/25/50/75/90 = 9/11/14/18/21 frames (n 965; Fox 10/12/15/18/21). Tails beyond "
                  "p10 / p90 are linear to 5 and 27 frames: an assumption."},
    "pre_decided": {
        "share": 0.34,
        "source": "public replays: 34% of out-of-shield actions are pre-decided (0-2 frames after actionable); not "
                  "used as a probability, quoted for context"},
    "same_frame": {"source": "no measured spread in the repo for two presses meant for one frame: counted, not priced"},
}
PROFILES = ("consistent", "typical")


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def p_normal(v: int, aim: float, sd: float) -> float:
    """Chance a press aimed at `aim` (frames, continuous) lands on integer frame v."""
    return _phi((v + 0.5 - aim) / sd) - _phi((v - 0.5 - aim) / sd)


def p_angle(v: float, aim: float, sd: float, step: float) -> float:
    return _phi((v + step / 2 - aim) / sd) - _phi((v - step / 2 - aim) / sd)


def reaction_cdf(t: float) -> float:
    q = sorted(HUMAN["reaction"]["quantiles"].items(), key=lambda kv: kv[1])
    pts = [(5.0, 0.0)] + [(float(f), p) for p, f in q] + [(27.0, 1.0)]
    if t <= pts[0][0]:
        return 0.0
    for (x0, p0), (x1, p1) in zip(pts, pts[1:]):
        if t <= x1:
            return p0 + (p1 - p0) * (t - x0) / (x1 - x0)
    return 1.0


# ---- actions ----------------------------------------------------------------------------------------------------------
def stick_at(angle_deg: float, toward: int, mag: float = 1.0) -> dict:
    """Main stick at `angle_deg` below horizontal on the `toward` side (+1 right / -1 left); in-game units."""
    a = math.radians(angle_deg)
    return {"StickX": round(toward * mag * math.cos(a), 4), "StickY": round(-mag * math.sin(a), 4)}


def ev(pad: dict, gap=0, hold: int = 1, label: str | None = None, angle: dict | None = None) -> dict:
    """One input event: `pad` pressed `gap` frames after the previous event ("auto" = the smallest gap at which the action
    comes out), held `hold` frames. angle {"deg": d, "toward": +1/-1, "mag": 1.0, "keep": {...}}: the stick is set from
    the angle (sweepable)."""
    return {"pad": dict(pad), "gap": gap, "hold": hold, "label": label, **({"angle": angle} if angle else {})}


def _aerial(name: str, facing: int) -> dict:
    return {"nair": {"A": True}, "uair": {"CStickY": 1.0}, "dair": {"CStickY": -1.0},
            "fair": {"CStickX": float(facing)}, "bair": {"CStickX": float(-facing)}}[name]


AERIAL_STATE = {"nair": "AttackAirN", "fair": "AttackAirF", "bair": "AttackAirB", "uair": "AttackAirHi",
                "dair": "AttackAirLw"}
SH = {"R": True}                     # shield held (R digital + full trigger in both runners)


def actions(char: str, facing: int = 1, toward: int = 1, situation: str = "shield") -> dict[str, dict]:
    """Named actions for a fighter. `facing` the fighter's facing, `toward` the opponent's side (+1 / -1). situation
    'shield' (out of a held shield: the shield stays held on the first press, a jump pressed after letting go is a
    shield release) or 'ground' (standing / free on the ground) or 'air'. Jigglypuff: no up-B out of shield (Sing), Rest
    and Pound out of the jump, shield drop Rest; Fox / Falco: jump shine."""
    a: dict[str, dict] = {}
    if situation == "air":
        for nm in AERIAL_STATE:
            a[nm] = {"events": [ev(_aerial(nm, facing), label=nm)], "first": [AERIAL_STATE[nm]],
                     "came_out": [AERIAL_STATE[nm]]}
        a["air dodge"] = {"events": [ev({"R": True}, label="R", angle={"deg": 45, "toward": toward})],
                          "first": ["EscapeAir", "LandingFallSpecial"], "came_out": ["EscapeAir", "LandingFallSpecial"]}
        if char == "Pr":
            a["rest"] = {"events": [ev({"B": True, "StickY": -1.0}, label="B+down")], "first": ["SpecialAirLw*", "SpecialLw*"],
                         "came_out": ["SpecialAirLw*", "SpecialLw*"]}
        return a
    sh = situation == "shield"
    base = SH if sh else {}
    jump = ev({**base, "X": True}, label="X")
    jfirst = ["KneeBend"]
    for nm, st in AERIAL_STATE.items():
        a[f"jc {nm}"] = {"events": [jump, ev(_aerial(nm, facing), gap="auto", label=nm)], "first": jfirst,
                         "came_out": [st]}
    # out of jumpsquat: the next input goes in before the jump leaves the ground (auto_from 1, not the jumpsquat)
    a["jc up smash"] = {"events": [jump, ev({"CStickY": 1.0}, gap="auto", label="C-up")], "first": jfirst,
                        "came_out": ["AttackHi4"], "auto_from": 1}
    for nm, side in (("wavedash in", toward), ("wavedash out", -toward)):
        a[nm] = {"events": [jump, ev({"R": True}, gap="auto", label="R+stick", angle={"deg": 30, "toward": side})],
                 "first": jfirst, "came_out": ["LandingFallSpecial"], "out_within": 3}
    if sh:
        a["shield grab"] = {"events": [ev({**SH, "A": True}, label="A")], "first": ["Catch"], "came_out": ["Catch"]}
        a["roll in"] = {"events": [ev({**SH, "StickX": float(toward)}, label="stick in")], "first": ["Escape*"],
                        "came_out": ["Escape*"]}
        a["roll away"] = {"events": [ev({**SH, "StickX": float(-toward)}, label="stick away")], "first": ["Escape*"],
                          "came_out": ["Escape*"]}
        a["spotdodge"] = {"events": [ev({**SH, "StickY": -1.0}, label="stick down")], "first": ["EscapeN"],
                          "came_out": ["EscapeN"]}
        # shield drop through a platform: the stick eased down (-0.475 for 4 frames, then -1: ssbm.engine.quick.oos "drop")
        drop = [ev({**SH, "StickY": -0.475}, hold=4, label="ease down"), ev({**SH, "StickY": -1.0}, gap=4, label="down")]
        for nm in ("nair", "fair", "bair", "uair", "dair"):
            a[f"shield drop {nm}"] = {"events": drop + [ev(_aerial(nm, facing), gap="auto", label=nm)],
                                      "first": ["Pass"], "came_out": [AERIAL_STATE[nm]], "platform": True}
    else:
        a["grab"] = {"events": [ev({"Z": True}, label="Z")], "first": ["Catch"], "came_out": ["Catch"]}
        a["jc grab"] = {"events": [jump, ev({"Z": True}, gap="auto", label="Z")], "first": jfirst, "came_out": ["Catch"],
                        "auto_from": 1}
    if char == "Pr":
        # Rest out of the jump: real Puffs jump at him (stick toward from the jumpsquat, then swung down with B)
        a["rest oos" if sh else "jump rest"] = {"events": [jump, ev({"B": True, "StickY": -1.0}, gap="auto", label="B+down")],
                                               "first": jfirst, "came_out": ["SpecialLw*", "SpecialAirLw*"],
                                               "drift": float(toward), "timed": True}
        a["pound oos" if sh else "jump pound"] = {"events": [jump, ev({"B": True, "StickX": float(toward)}, gap="auto",
                                                                      label="B+side")],
                                                 "first": jfirst, "came_out": ["SpecialS", "SpecialAirS"]}
        if sh:
            a["shield drop rest"] = {"events": drop + [ev({"B": True, "StickY": -1.0}, gap="auto", label="B+down")],
                                     "first": ["Pass"], "came_out": ["SpecialAirLw*", "SpecialLw*"], "platform": True}
        else:
            a["rest"] = {"events": [ev({"B": True, "StickY": -1.0}, label="B+down")], "first": ["SpecialLw*"],
                         "came_out": ["SpecialLw*"]}
    else:
        if sh:   # up-B out of shield: up starts the jump, B + up on the next frame (ssbm.engine.quick.oos "upb")
            a["up-B oos"] = {"events": [ev({**SH, "StickY": 1.0}, label="up"), ev({"B": True, "StickY": 1.0}, gap=1,
                                                                                 label="B+up")],
                             "first": ["KneeBend", "SpecialHi*", "SpecialAirHi*"], "came_out": ["SpecialHi*", "SpecialAirHi*"]}
    if char in ("Fx", "Fc"):
        a["jump shine"] = {"events": [jump, ev({"B": True, "StickY": -1.0}, gap="auto", label="B+down")], "first": jfirst,
                           "came_out": ["SpecialLw*", "SpecialAirLw*"]}
    return a


def custom(spec: dict) -> dict:
    """{"events": [{"pad": {...}, "gap": 0|n|"auto", "hold": 1, "angle": {...}}], "first": [...], "came_out": [...]}."""
    evs = [ev(e.get("pad", {}), e.get("gap", 0), int(e.get("hold", 1)), e.get("label"), e.get("angle"))
           for e in spec["events"]]
    if not evs:
        raise ValueError("action: at least one event")
    return {"events": evs, "first": list(spec.get("first") or spec.get("came_out") or []),
            "came_out": list(spec.get("came_out") or spec.get("first") or [])}


def expand(action: dict, delay: int, gaps: list[int], angle_off: float = 0.0, wait: dict | None = None) -> list[dict]:
    """Per-frame pads: `delay` frames of `wait`, then the events at their gaps (overlapping frames merge)."""
    wait = dict(wait or {})
    frames: dict[int, dict] = {}
    t = 0
    for i, e in enumerate(action["events"]):
        if i:
            t += gaps[i]
        pad = dict(e["pad"])
        if e.get("angle"):
            an = e["angle"]
            pad.update(an.get("keep", {}))
            pad.update(stick_at(an["deg"] + angle_off, an.get("toward", 1), an.get("mag", 1.0)))
        for k in range(e["hold"]):
            frames.setdefault(t + k, {}).update(pad)
    n = max(frames) + 1
    drift = action.get("drift")
    if drift:   # the stick held sideways after the first press (on it, out of shield, it would roll) up to the last
        for k in range(action["events"][0]["hold"], n):
            pad = frames.setdefault(k, {})
            if "StickX" not in pad and "StickY" not in pad:
                pad["StickX"] = float(drift)
    return [dict(wait) for _ in range(delay)] + [frames.get(k, {}) for k in range(n)]


def _named(nm: dict, m) -> str:
    return str(nm.get(m, m))


def _matches(name: str, pats: list[str]) -> bool:
    return any(name == p or (p.endswith("*") and name.startswith(p[:-1])) for p in pats)


def _seq(rows: list[dict], who: str, nm: dict, start: int = 0, upto: int | None = None) -> str:
    out, prev = [], None
    for j, r in enumerate(rows[start:upto], start):
        m = r[who]["motion"]
        if m != prev:
            out.append(f"{_named(nm, m)}@{j - start}")
            prev = m
    return " ".join(out[:14])


def _hits(rows: list[dict], who: str, nm: dict) -> list[int]:
    out = []
    for j in range(1, len(rows)):
        a, b = rows[j - 1][who], rows[j][who]
        cap = _named(nm, b["motion"]).startswith("Capture") and not _named(nm, a["motion"]).startswith("Capture")
        if b["percent"] > a["percent"] + 0.1 or cap:
            out.append(j)
    return out


def judge(rows: list[dict], runner, action: dict, success, start: int, within: int, last: int = 0) -> dict:
    """One run's verdict. start = the row of the first press (rows before it are the lead-in), last = the last press's
    offset from it (an action's `out_within`: its came_out state must follow the last press within that many frames,
    e.g. a wavedash lands within 3 frames of the air dodge, not after an air dodge in the air)."""
    nm_me, nm_op = runner.names_me, runner.names_opp
    names = [_named(nm_me, r["me"]["motion"]) for r in rows[start:]]
    first = next((j for j, n in enumerate(names) if _matches(n, action["first"])), None)
    out_at = next((j for j, n in enumerate(names) if _matches(n, action["came_out"])), None)
    if out_at is not None and action.get("out_within") is not None and out_at - last > action["out_within"]:
        out_at = None
    res = {"accepted": first is not None, "came_out": out_at is not None, "out_at": out_at}
    if success == "came_out":
        res["ok"] = out_at is not None
        res["why"] = "came out" if res["ok"] else ("first input not taken" if first is None else "did not come out")
        return res
    if success == "hit_first":
        hm = [j - start for j in _hits(rows, "me", nm_me) if start <= j <= start + within]
        ho = [j - start for j in _hits(rows, "opp", nm_op) if start <= j <= start + within]
        a, b = (hm[0] if hm else None), (ho[0] if ho else None)
        race = ("neither" if a is None and b is None else "hit them" if b is not None and (a is None or b < a)
                else "got hit" if a is not None and (b is None or a < b) else "trade")
        res.update(race=race, hit_at=b, hurt_at=a)
        res["ok"] = race == "hit them" and out_at is not None and (b is None or b >= out_at)
        res["why"] = ("hit first" if res["ok"] else race if out_at is not None else
                      "first input not taken" if first is None else
                      "got hit before it came out" if a is not None else "did not come out")
        if race == "hit them" and not res["ok"]:
            res["why"] = "hit them, but not with this move"
        return res
    if callable(success):
        res["ok"] = bool(success(rows, start))
        res["why"] = "condition held" if res["ok"] else "condition never held"
        return res
    raise ValueError(f"success: 'hit_first' | 'came_out', not {success!r}")


def _line(vals, f, after: int = 2) -> dict:
    """f(v) over vals in order, stopping once the window has closed: `after` failures in a row past a success."""
    out, seen, fails = {}, False, 0
    for v in vals:
        j = f(v)
        out[v] = j
        if j["ok"]:
            seen, fails = True, 0
        elif seen:
            fails += 1
            if fails >= after:
                break
    return out


def _runs(xs: list, step) -> list[list]:
    out: list[list] = []
    for v in sorted(xs):
        if out and abs(v - out[-1][1] - step) < 1e-6:
            out[-1][1] = v
        else:
            out.append([v, v])
    return out


def _txt(rs: list[list], unit: str) -> str:
    if not rs:
        return "never"
    f = lambda v: f"{v:g}"
    return ", ".join(f(a) if a == b else f"{f(a)} to {f(b)}" for a, b in rs) + f" {unit}"


class SceneRunner:
    """A constructed scene on the engine (engine_scene's formats). The actor is p1 (chars[0])."""

    def __init__(self, chars, stage="FD", place=None, before=None, opp=None, frames=None, backend=None,
                 situation="shield", tail=60):
        from ..mcp import tools as T
        self.T = T
        self.chars = [T.code(c) for c in chars]
        self.stage = stage
        self.backend = backend or T.default_backend()
        self.place = place or [{"x": 0, "state": "shield" if situation == "shield" else "standing"}, {"x": 9}]
        if situation == "shield" and before is None:
            before = [{"hold": {"R": True}, "until": [["self", "hitlag", ">", 0]], "max": 90}]
        self.before_raw = before or []
        self.opp_raw = opp or []
        self.wait = {"R": True} if situation == "shield" else {}
        self.tail = tail
        self.sc = T._scene(self.chars[0], self.chars[1], stage, self.backend)
        key = "tight:" + repr([self.chars, stage, self.backend, self.place])
        if key not in T._PLACED:
            pl = self.place
            T._PLACED[key] = self.sc.place(p1=pl[0] if pl else None, p2=pl[1] if len(pl) > 1 else None)
        self.key = T._PLACED[key]
        self.names_me = T._names(self.chars[0])
        self.names_opp = T._names(self.chars[1])
        self.before = T._steps(self.before_raw, self.chars, 0)
        self.opp = T._steps(self.opp_raw, self.chars, 1)
        self.runs = 0

    @staticmethod
    def _units(pad: dict) -> dict:
        """In-game stick values -> the engine pad's (ssbm.engine.pad.stick: raw = round(80 v), pad = raw / 127)."""
        from .pad import cstick, stick
        out = dict(pad)
        if "StickX" in pad or "StickY" in pad:
            out.update(stick(float(pad.get("StickX", 0.0)), float(pad.get("StickY", 0.0))))
        if "CStickX" in pad or "CStickY" in pad:
            out.update(cstick(float(pad.get("CStickX", 0.0)), float(pad.get("CStickY", 0.0))))
        return out

    def steps(self, pads: list[dict]) -> list[dict]:
        return self.before + [{"pad": self._units(p), "frames": 1} for p in pads] + [{"pad": {}, "frames": self.tail}]

    def _lead_end(self, rows) -> int:
        # the before program's until fires on a row; the next step starts on the following row
        if not self.before_raw:
            return 0
        conds = self.before_raw[-1].get("until")
        if not conds:
            return sum(int(s.get("frames", 1)) for s in self.before_raw)
        for j, r in enumerate(rows):
            if all(self._holds(r, c) for c in conds):
                return j + 1
        return len(rows)

    def _holds(self, r, c) -> bool:
        who, fld, op, val = c
        lab = "p1" if who in ("self", "p1") else "p2"
        v = r[lab][fld]
        if fld == "motion" and isinstance(val, (str, list)):
            ids = set(self.T.state_ids(self.chars[0 if lab == "p1" else 1], val))
            return (v in ids) == (op in ("in", "eq", "==", "="))
        return self.T._cmp(v, op, val)

    def _raw(self, pads):
        n = 200 + len(pads)
        self.runs += 1
        return self.sc.run(self.key, p1=self.steps(pads), p2=self.opp or None, n=n)

    def run(self, pads: list[dict]) -> tuple[list[dict], int]:
        rows = self._raw(pads)
        s = self._lead_end(rows)
        out = [{"me": r["p1"], "opp": r["p2"]} for r in rows]
        return out, s

    def cue_to_free(self, rows, free_row) -> int | None:
        hit = next((j for j, r in enumerate(rows) if r["me"]["hitlag"] > 0), None)
        return None if hit is None or free_row is None else free_row - hit

    def demo(self, pads: list[dict], frames: int) -> dict:
        prog = self.before_raw + [{"hold": self._units(p), "frames": 1} for p in pads] + [{"hold": {}, "frames": self.tail}]
        return {"engine_scene": {"chars": self.chars, "stage": self.stage, "place": self.place,
                                 "inputs": [prog, self.opp_raw], "frames": frames, "compact": False,
                                 **({"backend": self.backend} if self.backend != self.T.default_backend() else {})}}


def sweep(runner, action: dict, success="hit_first", delays: int = 30, gap_range: int = 15, angle_range: float = 30,
          angle_step: float = 5, within: int = 45, scan: tuple[int, int] = (0, 45), grid_cap: int = 0,
          samples: dict | None = None, profiles=PROFILES) -> dict:
    """The tightness answer for one action on one runner (see the module docstring). samples: {"delays": [ints, 0 = first
    free frame], "source": str} real players' delays for the same action (the replay corpus), priced directly."""
    t0 = time.time()
    evs = action["events"]
    cache: dict = {}

    def go(d, gaps, ang=0.0):
        k = (d, tuple(gaps), round(ang, 3))
        if k not in cache:
            pads = expand(action, d, gaps, ang, runner.wait)
            rows, s = runner.run(pads)
            j = judge(rows, runner, action, success, s + d, within, last=sum(gaps[1:]))
            j.update(_rows=rows, _start=s, _press=s + d, _pads=pads)
            cache[k] = j
        return cache[k]

    nominal = [0 if e["gap"] == "auto" else int(e["gap"]) for e in evs]
    probe = [g if evs[i]["gap"] != "auto" else 6 for i, g in enumerate(nominal)]
    # 1. first free frame: smallest scan delay whose first event is taken
    d0 = None
    for d in range(scan[0], scan[1] + 1):
        if go(d, probe)["accepted"]:
            d0 = d
            break
    if d0 is None:
        return {"error": f"the first input was never taken in delays {scan[0]}..{scan[1]} after the lead-in",
                "runs": len(cache), "seconds": round(time.time() - t0, 1)}
    # 2. nominal gaps: smallest gap at which it comes out (in order)
    gaps = list(probe)
    for i, e in enumerate(evs):
        if e["gap"] == "auto":
            for g in range(0, 16):
                trial = gaps[:i] + [g] + gaps[i + 1:]
                if go(d0, trial)["came_out"]:
                    gaps[i] = g
                    break
    # anchor: the first working delay at the nominal gaps, else the nominal delay
    drow = _line(range(0, delays + 1), lambda v: go(d0 + v, gaps))
    retimed = res_hint = None
    hint = getattr(runner, "recorded", None)
    hint = hint(action) if callable(hint) else None
    if not any(j["ok"] for j in drow.values()) and hint and len(hint["gaps"]) == len(gaps):
        # a replay: what the player really did (this action), his stick drift first, then his timing
        used = []
        if hint.get("drift") is not None and hint["drift"] != action.get("drift"):
            action = {**action, "drift": hint["drift"]}
            cache.clear()
            used.append("his drift")
            drow = _line(range(0, delays + 1), lambda v: go(d0 + v, gaps))
        hg = [g if i else 0 for i, g in enumerate(hint["gaps"])]
        if not any(j["ok"] for j in drow.values()) and go(d0 + hint["delay"], hg)["ok"]:
            gaps = hg
            used.append("his timing")
            drow = _line(range(0, delays + 1), lambda v: go(d0 + v, gaps))
        if any(j["ok"] for j in drow.values()):
            res_hint = {"recorded_delay": hint["delay"], "recorded_gaps": hint["gaps"][1:], "recorded_drift": hint.get("drift"),
                        "why": "nothing worked with the action's own inputs at their earliest; anchored on "
                               + " and ".join(used) + " (it worked)"}
    if not any(j["ok"] for j in drow.values()):
        # nothing works with the next input as early as possible (Rest's 2 active frames want the opponent in reach):
        # look for the gap that does work from the first free frame, then sweep the delay at that gap
        for i, e in enumerate(evs):
            if i and e["gap"] == "auto":
                f = lambda g, i=i: go(d0, gaps[:i] + [g] + gaps[i + 1:])
                row = _line(range(gaps[i] + 1, gaps[i] + max(gap_range, 20) + 1), f, after=1)
                hit = [g for g, j in row.items() if j["ok"]]
                if hit:
                    retimed = {e["label"] or f"event {i}": {"earliest_out": gaps[i], "earliest_working": hit[0]}}
                    gaps[i] = hit[0]
                    drow = _line(range(0, delays + 1), lambda v: go(d0 + v, gaps))
                    break
    anchor_d = d0 + next((v for v, j in drow.items() if j["ok"]), 0)
    res: dict = {"first_free": "delay 0 = the first frame the game took the first input (found by trying)",
                 **({"drift": action["drift"]} if action.get("drift") else {}),
                 "nominal_gaps": {evs[i]["label"] or f"event {i}": g for i, g in enumerate(gaps) if i}}
    if res_hint:
        res["retimed"] = res_hint
    if retimed:
        res["retimed"] = {**retimed, "why": "nothing worked with the input at its earliest; the sweep is anchored on the "
                                             "earliest gap that works from the first free frame"}
    dims: dict = {}
    dims["delay"] = {"values": list(drow), "ok": [v for v, j in drow.items() if j["ok"]], "unit": "frames after the first free frame",
                     "step": 1, "why": {v: j["why"] for v, j in drow.items()}, "cap": delays}
    for i, e in enumerate(evs):
        if not i:
            continue
        f = lambda g, i=i: go(anchor_d, gaps[:i] + [g] + gaps[i + 1:])
        row = {**_line(range(gaps[i] - 1, -1, -1), f), **_line(range(gaps[i], gaps[i] + gap_range + 1), f)}
        row = dict(sorted(row.items()))
        lab = f"gap {evs[i - 1]['label'] or i - 1} -> {e['label'] or i}"
        dims[lab] = {"values": list(row), "ok": [g for g, j in row.items() if j["ok"]], "unit": "frames between the presses",
                     "step": 1, "event": i, "why": {g: j["why"] for g, j in row.items()}, "cap": gaps[i] + gap_range}
    ang_ev = next((i for i, e in enumerate(evs) if e.get("angle")), None)
    if ang_ev is not None:
        base = evs[ang_ev]["angle"]["deg"]
        offs = [round(x * angle_step, 3) for x in range(-int(angle_range // angle_step), int(angle_range // angle_step) + 1)
                if -10 <= base + x * angle_step <= 90]
        row = {base + o: go(anchor_d, gaps, o) for o in offs}
        dims["angle"] = {"values": list(row), "ok": [a for a, j in row.items() if j["ok"]],
                         "unit": "degrees below horizontal", "step": angle_step, "nominal": base,
                         "why": {a: j["why"] for a, j in row.items()}}
    # 3. windows, edges and demos
    win: dict = {}
    for name, dm in dims.items():
        rs = _runs(dm["ok"], dm["step"])
        w = {"works": _txt(rs, dm["unit"].split(" ")[0]), "ranges": rs,
             "width": len(dm["ok"]) if name != "angle" else (round(sum(b - a for a, b in rs) + dm["step"] * len(rs), 1) if rs else 0)}
        if name != "delay" and name != "angle":
            w["nominal"] = gaps[dm["event"]]
        if dm.get("cap") is not None and dm["ok"] and max(dm["ok"]) >= dm["cap"]:
            w["open_end"] = f"still works at {dm['cap']}, the end of the sweep"
        if name == "angle" and dm["ok"] and ((min(dm["ok"]) == min(dm["values"]) > -10)
                                             or (max(dm["ok"]) == max(dm["values"]) < 90)):
            w["open_end"] = f"works at an edge of the swept angles ({min(dm['values']):g} to {max(dm['values']):g}): widen angle_range"
        fails = {v: dm["why"][v] for v in dm["values"] if v not in dm["ok"]}
        if fails:
            w["misses"] = _compress(fails)
        win[name] = w
    res["window"] = win
    nm_me, nm_op = runner.names_me, runner.names_opp

    def brief(j, label):
        s = j["_start"]
        d = {"what": label, "verdict": j["why"], "me": _seq(j["_rows"], "me", nm_me, s, s + 60),
             "opp": _seq(j["_rows"], "opp", nm_op, s, s + 60)}
        for k in ("race", "hit_at", "hurt_at", "out_at"):
            if j.get(k) is not None:
                d[k] = j[k]
        return d

    ok_d = dims["delay"]["ok"]
    if ok_d:
        last = max(ok_d)
        j_edge = drow[last]
        res["edge"] = {**brief(j_edge, f"latest delay that works: {last}"),
                       "demo": runner.demo(j_edge["_pads"], 60 + len(j_edge["_pads"]) + j_edge["_start"])}
        miss = next((v for v in dims["delay"]["values"] if v > last), None)
        if miss is not None:
            jm = drow[miss]
            res["tipper"] = {**brief(jm, f"one frame later (delay {miss}) misses"),
                             "demo": runner.demo(jm["_pads"], 60 + len(jm["_pads"]) + jm["_start"])}
        first_ok = min(ok_d)
        jf = drow[first_ok]
        res["fastest"] = brief(jf, f"earliest delay that works: {first_ok}")
    else:
        res["note"] = "no delay works at the nominal gaps: see window.*.misses"
        res["closest"] = brief(drow[0], "delay 0")
    # 4. grid (sim only, small): a joint window
    grid = None
    if grid_cap:
        axes = [("delay", dims["delay"]["values"])]
        for name, dm in dims.items():
            if name.startswith("gap"):
                axes.append((name, dm["values"]))
        if "angle" in dims:
            axes.append(("angle", dims["angle"]["values"]))
        n = math.prod(len(v) for _, v in axes)
        if n <= grid_cap:
            grid = {}
            for combo in itertools.product(*[v for _, v in axes]):
                c = dict(zip([a for a, _ in axes], combo))
                g2 = list(gaps)
                for name, dm in dims.items():
                    if name.startswith("gap"):
                        g2[dm["event"]] = c[name]
                ang = c.get("angle", 0) - (dims["angle"]["nominal"] if "angle" in dims else 0)
                grid[combo] = go(d0 + c["delay"], g2, ang)["ok"]
            res["grid"] = {"axes": [a for a, _ in axes], "cells": n, "work": sum(grid.values())}
    res["difficulty"] = difficulty(action, dims, gaps, grid, runner, drow, samples, profiles, anchor_d - d0)
    res["runs"] = len(cache)
    res["seconds"] = round(time.time() - t0, 1)
    return res


def _compress(fails: dict) -> dict:
    """{value: why} -> {why: 'v1..v2, v3'}"""
    by: dict = {}
    for v, w in fails.items():
        by.setdefault(w, []).append(v)
    return {w: ", ".join(f"{a:g}" if a == b else f"{a:g}..{b:g}" for a, b in _runs(vs, _step(vs))) for w, vs in by.items()}


def _step(vs):
    s = sorted(vs)
    d = [b - a for a, b in zip(s, s[1:]) if b > a]
    return min(d) if d else 1


def _new_presses(action: dict, wait: dict) -> list[list[str]]:
    """Per event, the inputs that are new on its frame (not already held)."""
    out = []
    held = {k for k, v in (wait or {}).items() if v}
    for e in action["events"]:
        pad = {k: v for k, v in e["pad"].items() if v}
        if e.get("angle"):
            pad["Stick"] = True
        keys = set()
        for k in pad:
            keys.add("Stick" if k in ("StickX", "StickY") else "C-Stick" if k in ("CStickX", "CStickY") else k)
        out.append(sorted(keys - held))
        held = keys
    return out


def _best_aim(vals: list, ok: list, pfn, lo: float, hi: float, step: float) -> tuple[float, float]:
    best = (0.0, lo)
    a = lo
    while a <= hi + 1e-9:
        p = sum(pfn(v, a) for v in ok)
        if p > best[0]:
            best = (p, a)
        a += step
    return best


def difficulty(action, dims, gaps, grid, runner, drow, samples, profiles, anchor_rel) -> dict:
    presses = _new_presses(action, runner.wait)
    seqd = [{"between": k, "window_frames": len(dims[k]["ok"]),
             "works": _txt(_runs(dims[k]["ok"], 1), "frames")} for k in dims if k.startswith("gap")]
    out = {"inputs": len(action["events"]),
           "presses": [{"event": e["label"] or i, "new": p} for i, (e, p) in enumerate(zip(action["events"], presses))],
           "same_frame_presses": [e["label"] or i for i, (e, p) in enumerate(zip(action["events"], presses)) if len(p) >= 2],
           "sequenced": seqd}
    if "angle" in dims:
        rs = _runs(dims["angle"]["ok"], dims["angle"]["step"])
        out["stick"] = {"works": _txt(rs, "deg below horizontal"),
                        "width_deg": round(sum(b - a + dims["angle"]["step"] for a, b in rs), 1)}
    if out["same_frame_presses"]:
        out["same_frame_note"] = HUMAN["same_frame"]["source"]
    dv, dok = dims["delay"]["values"], dims["delay"]["ok"]
    p: dict = {}
    for prof in profiles:
        sd = HUMAN["interval_sd"][prof]
        pd, aim = _best_aim(dv, dok, lambda v, a: p_normal(v, a, sd), -1, max(dv) + 1, 0.25)
        parts = {"delay": round(pd, 3)}
        for k, dm in dims.items():
            if k.startswith("gap"):
                pg, _ = _best_aim(dm["values"], dm["ok"], lambda v, a: p_normal(v, a, sd), min(dm["values"]) - 1,
                                  max(dm["values"]) + 1, 0.25)
                parts[k] = round(pg, 3)
            if k == "angle":
                asd = HUMAN["angle_sd"][prof]
                pa, _ = _best_aim(dm["values"], dm["ok"], lambda v, a: p_angle(v, a, asd, dm["step"]), min(dm["values"]),
                                  max(dm["values"]), 1.0)
                parts["angle"] = round(pa, 3)
        tot = math.prod(parts.values())
        entry = {"p": round(tot, 3), "by_dim": parts, "aim_delay": aim,
                 "model": "each input aimed at the middle of its window, timing spread = a practiced interval "
                          f"({sd} f SD, {prof}), angle spread {HUMAN['angle_sd'][prof]} deg; dimensions independent, "
                          "each at the others' best value"}
        if grid:
            entry["p_joint"] = round(_joint(grid, dims, prof), 3)
            entry["model"] += "; p_joint integrates the whole grid instead (no independence guess)"
        p[f"planned_{prof}"] = entry
    j0 = drow.get(0)
    cue = runner.cue_to_free(j0["_rows"], j0["_press"]) if j0 is not None else None
    if cue is not None:
        pr = sum(reaction_cdf(cue + v + 0.5) - reaction_cdf(cue + v - 0.5) for v in dok)
        p["reaction"] = {"p_delay": round(pr, 3), "cue_to_free_frames": cue,
                         "model": "the first press as a reaction to the hit (no anticipation): measured reaction times; "
                                  "the other inputs not included"}
    if samples and samples.get("delays"):
        ds = samples["delays"]
        inside = sum(1 for d in ds if d in set(dok))
        p["real_players"] = {"p_delay": round(inside / len(ds), 3), "n": len(ds),
                             "median_delay": sorted(ds)[len(ds) // 2], "source": samples.get("source"),
                             "model": "share of real players' delays for this action that fall in the delay window"}
    p["sources"] = {k: HUMAN[k]["source"] for k in ("interval_sd", "angle_sd", "reaction")}
    out["chance"] = p
    w = dims["delay"]["ok"]
    out["read"] = _read(out, len(w), dims)
    return out


def _joint(grid: dict, dims: dict, prof: str) -> float:
    axes = ["delay"] + [k for k in dims if k.startswith("gap")] + (["angle"] if "angle" in dims else [])
    sd, asd = HUMAN["interval_sd"][prof], HUMAN["angle_sd"][prof]
    # coordinate ascent on the aims
    aims = {}
    for a in axes:
        ok = sorted({c[axes.index(a)] for c, v in grid.items() if v}) or dims[a]["values"]
        aims[a] = sum(ok) / len(ok)

    def pv(a, v, aim):
        return p_angle(v, aim, asd, dims["angle"]["step"]) if a == "angle" else p_normal(v, aim, sd)

    def total():
        s = 0.0
        for c, v in grid.items():
            if v:
                s += math.prod(pv(a, c[i], aims[a]) for i, a in enumerate(axes))
        return s
    best = total()
    for _ in range(3):
        for a in axes:
            vals = dims[a]["values"]
            step = 1.0 if a == "angle" else 0.25
            x = min(vals) - (0 if a == "angle" else 1)
            while x <= max(vals) + 1e-9:
                old = aims[a]
                aims[a] = x
                t = total()
                if t > best:
                    best = t
                else:
                    aims[a] = old
                x += step
    return best


def _read(out: dict, dwin: int, dims: dict) -> str:
    bits = [f"{out['inputs']} input{'s' if out['inputs'] > 1 else ''}"]
    bits.append(f"a {dwin}-frame window from the first free frame" if dwin else "no working delay")
    for s in out["sequenced"]:
        bits.append(f"{s['between'].replace('gap ', '')} within {s['window_frames'] or 0} frame(s)")
    if out.get("stick"):
        bits.append(f"stick within {out['stick']['width_deg']} deg")
    if out["same_frame_presses"]:
        bits.append("same-frame press: " + ", ".join(map(str, out["same_frame_presses"])))
    c = out["chance"]
    pc, pt = c.get("planned_consistent", {}), c.get("planned_typical", {})
    if pc:
        k = "p_joint" if "p_joint" in pc else "p"
        bits.append(f"planned: {pc[k]:.0%} for a consistent master, {pt[k]:.0%} typical")
    if "reaction" in c:
        bits.append(f"on reaction to the hit: {c['reaction']['p_delay']:.0%}")
    if "real_players" in c:
        bits.append(f"real players' delays inside: {c['real_players']['p_delay']:.0%} of {c['real_players']['n']}")
    return "; ".join(bits)


def scene(chars, action, stage="FD", place=None, before=None, opp=None, situation="shield", success="hit_first",
          delays=30, gap_range=15, angle_range=30, angle_step=5, within=45, backend=None, grid_cap=600, facing=None,
          toward=None, samples=None, drift=None) -> dict:
    """Tightness on a constructed scene (sim by default). action: a name from actions() or a custom() spec."""
    r = SceneRunner(chars, stage, place, before, opp, backend=backend, situation=situation)
    pl = r.place
    x0, x1 = float(pl[0].get("x", -10)), float(pl[1].get("x", 10)) if len(pl) > 1 else 10.0
    tw = toward if toward is not None else (1 if x1 >= x0 else -1)
    fc = facing if facing is not None else int(pl[0].get("facing", tw))
    act = with_drift(resolve(action, r.chars[0], fc, tw, situation), drift, tw)
    out = sweep(r, act, success, delays, gap_range, angle_range, angle_step, within, grid_cap=grid_cap, samples=samples)
    return {"chars": r.chars, "stage": stage, "backend": r.backend, "action": action if isinstance(action, str) else "custom",
            "success": success, **out}


def with_drift(act: dict, drift, toward: int) -> dict:
    """drift: None (the action's default), 'toward' | 'away' | 'none', or a number (+ = toward the opponent)."""
    if drift is None:
        return act
    v = {"toward": 1.0, "away": -1.0, "none": 0.0}.get(drift, drift) if isinstance(drift, str) else float(drift)
    return {**act, "drift": float(v) * toward}


def resolve(action, char: str, facing: int, toward: int, situation: str) -> dict:
    if isinstance(action, dict):
        return custom(action)
    menu = actions(char, facing, toward, situation)
    key = str(action).strip().lower()
    alias = {"jc nair": "jc nair", "jump nair": "jc nair", "nair oos": "jc nair", "rest": "rest oos" if situation == "shield" else "rest",
             "up smash oos": "jc up smash", "usmash oos": "jc up smash", "grab": "shield grab" if situation == "shield" else "grab",
             "wavedash": "wavedash in", "upb oos": "up-B oos", "up b oos": "up-B oos", "jump rest": "rest oos" if situation == "shield" else "jump rest"}
    for nm in ("fair", "bair", "uair", "dair"):
        alias[f"jump {nm}"] = f"jc {nm}"
        alias[f"{nm} oos"] = f"jc {nm}"
    low = {k.lower(): k for k in menu}           # "up-B oos" is spelled with a capital in the menu
    key = low.get(alias.get(key, key).lower())
    if key is None:
        raise ValueError(f"unknown action {action!r} for {char} ({situation}); have: {', '.join(menu)}")
    return menu[key]
