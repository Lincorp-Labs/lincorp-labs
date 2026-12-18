"""Engine-measured landing lag, throws and ledge options: the "landing", "throws" and "ledge"
sections of data/gt/live/<code>.json.

Run through the live CLI (it merges the sections into the existing file):
    python -m ssbm.gt.live --sections landing,throws,ledge [--only Fx,Sk] [--workers 4]

One engine boot per character on Final Destination (GrNLa.dat, flat floor at y=0, ledges at
x=+-85.5657): P1 is the measured character, P2 is the dummy (Marth, DUMMY), standing at x=60
except for throws. Conventions follow ssbm.gt.live: frame 1 is the frame whose input started
the action, trace row k is the state after frame k (the worker records it at the start of
the next frame). Every number comes with the input program and the state sequence
("motions": [name, first frame]) it was derived from.

Actionability is tested, not inferred from state names: `first_actionable` presses A on frame
f and calls f actionable when P1's motion state after that frame differs from the same run
without the press (a binary search, seeded with the first frame in Wait/Fall or with the
script's interrupt flag, plus the frames around each state change before it). In Wait this
starts a jab, in the air an aerial, in Landing an attack once the lag is over; states with
empty IASA callbacks (LandingAir*, Throw*, the getups, CliffJump2) ignore it. "actionable" is
the first such frame; "actionable_continuous_from" is added when actionability is not
continuous from there (a ledge jump whose CliffJump2 ends on the frame it lands: an aerial is
possible on exactly that frame, then come the Landing frames).

landing (per aerial nair/fair/bair/uair/dair; ftCo_AttackAir.c, ftCo_LandingAir.c)
  reference   the aerial performed 100 units above the floor, the position re-pinned before
              every frame so the whole animation plays in the air, recording the script flag
              cmd_vars[0] (ftCo_AttackAir_EnterFromMsid clears it, the aerial's script sets it
              while a landing is laggy; ftCo_LandingAir_EnterWithLag reads it), the interrupt
              flag, the vertical velocity, the ECB bottom (CollData.ecb.bottom.y) and the
              hitboxes (the complete aerial: a move started at y=70 can land before its last hit);
  landing map from a fall at terminal velocity the start height is chosen from the reference
              so that the ECB bottom crosses the floor on aerial frame k, for every k; the
              state entered (LandingAir* = laggy, Landing = auto-cancelled) is the result, the
              cmd_vars[0] windows are the cross-check;
  lag         landing on a laggy frame (middle of the window, interrupt flag clear) without
              and with an L/R press on the landing frame (x67F < PlCo xE4 = 7 -> lag / xE8 = 2,
              truncated, minimum 1), and on an auto-cancel frame. lag = first actionable frame
              - landing frame: the landing frame is the first lag frame. Hitboxes the landing
              state spawns are recorded (frame 1 = landing frame). The L/R press window is
              checked by pressing 0..8 frames before landing (nair).
  plain       a fall at terminal velocity (Landing, IASA after normal_landing_lag frames), a slow
              fall (self_vel.y > -PlCo x310 = -1 at touchdown: ft_80082B1C enters Wait, no
              landing lag) and a short hop / full hop from standing.
throws (ftCo_Throw.c)
  Grab from standing (Z) with the dummy at the nearest distance from GRAB_DISTANCES that
  reaches CatchWait; from CatchWait's first frame the throw direction is pressed once (stick
  crossing PlCo x98/xB0, ftCo_800DD1E4) with the dummy at each of THROW_PERCENTS. Recorded:
  release frame (the thrower's victim_gobj is cleared by ftCo_800DDDE4; real frames, so it
  includes the hitlag of a throw hitbox that hits the held dummy, and the weight scaling) and
  the thrower's animation frame at release (the script's frame), the thrower's xDF4[0]
  throw parameters at release (damage, angle, KBG, WKB, BKB, element; [1] is the kind-1 "throw"
  entry; some scripts set them after frame 1, "throw_params_changed_on" lists when),
  script hitboxes that come out during the throw, every change of the dummy's percent, the
  dummy's states after release, kb_applied / kb angle / hitstun (mv.co.damage.x0) / knockback
  velocity, and the thrower's first actionable frame. Weight-dependent throws play at
  1 / (dummy weight x PlCo x37C) speed (ftCo_800DD4B0), so the dummy is part of the result.
  A forward throw that goes into the cargo carry (DK) adds "cargo <direction> throw" entries:
  A + stick from the carry's first frame (ftCo_8009BF3C). Pummel: A in CatchWait.
ledge (ftcliffcommon.c, ftCo_CliffWait.c, ftCo_Cliff{Climb,Attack,Escape,Jump}.c)
  intangibility  fall beside the left ledge with no input; intangible frames counted from the
              first CliffCatch frame (CliffCatch's script body state + the 30 frames
              ftCo_8009A804 grants with ftColl_8007B760(PlCo x49C));
  options     from the scenario applier's hang (frozen before CliffWait's first frame) at 0%
              (Quick) and 100% (Slow, PlCo x488): stick toward the stage (after the mandatory
              neutral frame), A, R, X. "late" = input after 40 frames of CliffWait, when the
              hang intangibility is over: the option's own frame data (actionable, intangible,
              hitboxes, position). "immediate" = input on the first possible frame: what the
              hurt state really is, leftover hang intangibility included.

Torn reads: the worker samples memory at VI BeginField. When a frame's game logic runs long,
that instant can fall inside HSD_GObj_RunProcs (gm_801A4D34 runs the logic once per queued pad
sample, so no frame is lost and inputs keep their frames, but the sample is half-updated).
Every trace includes gm_80479D58.unk_0, which counts completed logic frames: a half-updated
sample shows no advance, the next one the catch-up (+2) and is complete. "torn_rows" lists the
rows whose count did not advance by exactly one (frame numbers in the entry's own convention),
so a tear shows as a pair [t, t+1] with t the half-updated row; a lone first row means the run
started from a half-updated point (a savestate saved at such a sample), which does not shift
the frames after it.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache

from .. import scenario as scn
from ..config import DATA
from ..engine import layout as L
from ..engine.apply import Applier, FighterRef, main_ledge, stage_geometry
from ..engine.felk import Engine  # noqa: F401  (types)
from ..engine.sim import backend_label, launch_engine          # SSBM_ENGINE, default the sim (2026-11-13)
from ..engine.gecko import MatchSpec, Slot
from .live import HIT_SIZE, MS, _spans, motion_names

STAGE = "GrNLa.dat"
DUMMY = "Ms"
DUMMY_X = 60.0
EXTRA = ("landing", "throws", "ledge")
X0 = -30.0                 # P1's x for landing tests
REF_Y = 100.0              # reference aerials are pinned here (FD camera top is 114)
LOGIC = L.symbols()["gm_80479D58"].address    # .unk_0: logic frames completed (gm_801A4D34)
PROBE = {"A": True}
LR_PRESS = {"R": True, "TriggerRight": 1.0}
WAIT, FALL = MS["ftCo_MS_Wait"], MS["ftCo_MS_Fall"]
CLIFF_CATCH, CLIFF_WAIT = MS["ftCo_MS_CliffCatch"], MS["ftCo_MS_CliffWait"]
ALLOW_INTERRUPT = 0x80     # Fighter+0x2218 bit 0 (MSB-first bitfield)

AERIALS = [("neutral air", {"A": True}), ("forward air", {"CStickX": 1.0}), ("back air", {"CStickX": -1.0}),
           ("up air", {"CStickY": 1.0}), ("down air", {"CStickY": -1.0})]
THROWS = [("forward throw", "ThrowF", {"StickX": 1.0}), ("back throw", "ThrowB", {"StickX": -1.0}),
          ("up throw", "ThrowHi", {"StickY": 1.0}), ("down throw", "ThrowLw", {"StickY": -1.0})]
# cargo carry (DK's forward throw): A/B with the stick held picks the throw (ftCo_8009BF3C);
# the stick alone walks, turns or jumps
CARGO_THROWS = [("forward throw", {"A": True, "StickX": 1.0}), ("back throw", {"A": True, "StickX": -1.0}),
                ("up throw", {"A": True, "StickY": 1.0}), ("down throw", {"A": True, "StickY": -1.0})]
GRAB_DISTANCES = (10.0, 7.0, 13.0, 5.0, 16.0, 20.0, 25.0, 30.0, 36.0, 42.0)
THROW_PERCENTS = (0, 100)
LEDGE_PERCENTS = (0, 100)
LEDGE_WAIT = 40
LEDGE_DROPS = [(7.0, 6.0), (10.0, 10.0), (4.0, 3.0), (12.0, 16.0), (6.0, 20.0), (15.0, 2.0)]

# (key, type, Fighter field or raw offset, extra offset)
BASIC = [("motion", "s32", "motion_id", 0), ("frame", "f32", "cur_anim_frame", 0), ("flags", "u8", 0x2218, 0),
         ("hurt_script", "s32", "x1988", 0), ("hurt_game", "s32", "x198C", 0), ("intang", "s32", "x1990", 0),
         ("invinc", "s32", "x1994", 0), ("air", "s32", "ground_or_air", 0), ("x", "f32", "cur_pos", 0),
         ("y", "f32", "cur_pos", 4), ("vx", "f32", "self_vel", 0), ("vy", "f32", "self_vel", 4),
         ("percent", "f32", "x1830_percent", 0)]
MINIMAL = [("motion", "s32", "motion_id", 0), ("frame", "f32", "cur_anim_frame", 0), ("air", "s32", "ground_or_air", 0),
           ("y", "f32", "cur_pos", 4), ("vy", "f32", "self_vel", 4)]
AERIAL = BASIC + [("cmd0", "u32", "cmd_vars", 0), ("lr", "u8", "x67F", 0), ("ecb_bottom", "f32", "coll_ecb", 0xC)]
# mv.co.damage.x0 (fp+0x2340) is the hitstun counter while in a damage state (ftCo_Damage.c)
VICTIM = BASIC + [("kb", "f32", "kb_applied", 0), ("kb_angle", "s32", "x1848_kb_angle", 0),
                  ("hitstun", "f32", 0x2340, 0), ("kbvx", "f32", "x8c_kb_vel", 0), ("kbvy", "f32", "x8c_kb_vel", 4),
                  ("grabbed_by", "u32", "victim_gobj", 0)]
THROWER = BASIC + [("victim", "u32", "victim_gobj", 0)]


def _addr(fp: int, field, extra: int = 0) -> int:
    return fp + (field if isinstance(field, int) else L.fighter_offset(field)) + extra


def _capsule_ops(base: int) -> list:
    return [("s32", base), ("f32", base + 0xC), ("s32", base + 0x20), ("u32", base + 0x24), ("u32", base + 0x28),
            ("u32", base + 0x2C), ("f32", base + 0x1C), ("u32", base + 0x30)]


class Tracer:
    """Trace ops for chosen fighters (fields, live hit capsules x914[], throw capsules xDF4[])
    plus the logic-frame counter, and the decoder for the rows Engine.run returns."""

    def __init__(self, fps: list[int], spec: dict[int, tuple[list, int, int]]):
        self.ops: list = [("u32", LOGIC)]
        self.plan = []
        for slot, (fields, nhit, nthrow) in spec.items():
            fp = fps[slot]
            self.plan.append((slot, fields, nhit, nthrow))
            self.ops += [(t, _addr(fp, f, x)) for _, t, f, x in fields]
            for i in range(nhit):
                self.ops += _capsule_ops(fp + L.fighter_offset("x914") + i * HIT_SIZE)
            for i in range(nthrow):
                self.ops += _capsule_ops(fp + L.fighter_offset("xDF4") + i * HIT_SIZE)

    def decode(self, rows: list[list]) -> list[dict]:
        out = []
        for row in rows:
            d = {"j": row[0], "logic": row[1]}
            i = 2
            for slot, fields, nhit, nthrow in self.plan:
                f: dict = {}
                for key, *_ in fields:
                    f[key] = row[i]
                    i += 1
                f["hits"] = []
                for _ in range(nhit):
                    st, dmg, ang, kbg, wkb, bkb, r, el = row[i:i + 8]
                    i += 8
                    if st:
                        f["hits"].append((round(dmg, 2), ang, kbg, wkb, bkb, round(r, 3), el))
                f["throw"] = []
                for _ in range(nthrow):
                    st, dmg, ang, kbg, wkb, bkb, r, el = row[i:i + 8]
                    i += 8
                    f["throw"].append({"damage": round(dmg, 2), "angle": ang, "kbg": kbg, "wkb": wkb, "bkb": bkb,
                                       "element": el})
                d[slot] = f
            out.append(d)
        return out

    def raw(self, eng: Engine, pads: list[dict]) -> list[list]:
        """eng.run with these ops: rows [j, logic count, values ...]. The sim runs whole logic frames, so no sample
        can tear, and it does not map gm_80479D58: there the count is None (torn() then finds nothing)."""
        if getattr(eng, "backend", "dolphin") == "sim":
            return [[r[0], None, *r[1:]] for r in eng.run(pads, trace=self.ops[1:])]
        return eng.run(pads, trace=self.ops)

    def run(self, eng: Engine, slot: str | None, program: list[dict], n: int, port: int = 0) -> list[dict]:
        """Load `slot` (None: run from the current point), then n frames of `program` on `port`."""
        if slot:
            eng.load(slot)
        return self.decode(self.raw(eng, inputs(program, n, port)))


def inputs(program: list[dict], n: int, port: int = 0) -> list[dict]:
    return [{port: program[j]} if j < len(program) and program[j] else {} for j in range(n)]


def trim(program: list[dict]) -> list[dict]:
    """The program as recorded: per-frame pads up to the last non-empty one."""
    last = max((i for i, p in enumerate(program) if p), default=-1)
    return program[:last + 1]


def torn(rows: list[dict], offset: int = 0) -> list[int]:
    """Rows whose completed-logic count did not advance by exactly one: a half-updated sample
    (no advance) and the catch-up sample after it (+2). None on the sim, which cannot tear (Tracer.raw)."""
    if any(r["logic"] is None for r in rows):
        return []
    return [r["j"] - offset for prev, r in zip(rows, rows[1:]) if (r["logic"] - prev["logic"]) & 0xFFFFFFFF != 1]


def motions(rows: list[dict], names: dict, slot: int = 0, offset: int = 0) -> list[list]:
    """[[state name, first frame], ...] over rows (frame = row j - offset)."""
    out: list[list] = []
    for r in rows:
        n = names.get(r[slot]["motion"], r[slot]["motion"])
        if not out or out[-1][0] != n:
            out.append([n, r["j"] - offset])
    return out


def hit_windows(rows: list[dict], slot: int = 0, offset: int = 0) -> list[dict]:
    """Hitbox windows by parameter set (as ssbm.gt.live.measure_move)."""
    by: dict = {}
    for r in rows:
        for h in r[slot]["hits"]:
            by.setdefault(h, set()).add(r["j"] - offset)
    wins = {k: _spans(sorted(v)) for k, v in by.items()}
    return [{"damage": k[0], "angle": k[1], "kbg": k[2], "wkb": k[3], "bkb": k[4], "size": k[5], "element": k[6],
             "frames": v} for k, v in sorted(wins.items(), key=lambda kv: kv[1][0][0])]


def hurt_spans(rows: list[dict], slot: int = 0, offset: int = 0) -> tuple[list, list]:
    """(intangible spans, invincible spans): fighter-level hurt state max(x1988, x198C)."""
    st = [(r["j"] - offset, max(r[slot]["hurt_script"], r[slot]["hurt_game"])) for r in rows]
    return _spans([f for f, h in st if h == 2 and f > 0]), _spans([f for f, h in st if h == 1 and f > 0])


def first_actionable(eng: Engine, slot: str, program: list[dict], base: list[dict], lo: int, hi: int,
                     fp: int, est: int | None = None, port: int = 0) -> tuple[int | None, int | None]:
    """(first, continuous_from): engine frames j in [lo, hi] on which PROBE (an A press) changes
    P1's motion after the frame (point j+1) relative to `base` (decoded rows of the same
    program without it). continuous_from is found by binary search, assuming that from some
    frame on every frame is actionable (Wait, Fall, Landing after its lag). first also checks
    the frames around each state change in `base` before that: the frame an animation ends
    can be actionable on its own (CliffJump2 -> Fall then Landing in one frame: an aerial is
    possible on exactly that frame, the next frames are landing lag). (None, None) if not even
    frame hi is actionable."""
    op = [("s32", fp + L.fighter_offset("motion_id"))]
    seen: dict[int, bool] = {}

    def ok(j: int) -> bool:
        if j not in seen:
            seq = inputs(program, j + 1, port)
            seq[j] = {port: {**(seq[j].get(port) or {}), **PROBE}}
            eng.load(slot)
            rows = eng.run(seq, trace=op)
            seen[j] = rows[j + 1][1] != base[j + 1][0]["motion"]
        return seen[j]

    hi = min(hi, len(base) - 2)
    if est is not None and lo < est <= hi and ok(est) and not ok(est - 1):
        tail = est
    elif not ok(hi):
        return None, None
    else:
        a, b = lo, hi
        while a < b:
            mid = (a + b) // 2
            if ok(mid):
                b = mid
            else:
                a = mid + 1
        tail = a
    changes = [r["j"] - 1 for p, r in zip(base, base[1:]) if r[0]["motion"] != p[0]["motion"]]
    cands = sorted({c + d for c in changes for d in (0, 1) if lo <= c + d < tail})
    first = next((c for c in cands if ok(c)), tail)
    return first, tail


def actionable_fields(fa: tuple[int | None, int | None], offset: int, landing: int | None = None) -> dict:
    """first_actionable's engine frames -> the entry's frame numbers (frame = j + offset);
    with a landing frame, lag = actionable - landing frame."""
    first, tail = fa
    d: dict = {"actionable": first + offset if first is not None else None}
    if tail is not None and tail != first:
        d["actionable_continuous_from"] = tail + offset
    if landing is not None:
        d["lag"] = first + offset - landing if first is not None else None
    return d


def state_estimate(rows: list[dict], after: int, slot: int = 0) -> int | None:
    """Engine frame of the first row after `after` in Wait/Fall or with the interrupt flag (the
    frame whose logic made it so) - a seed for first_actionable."""
    r = next((r for r in rows if r["j"] > after and (r[slot]["motion"] in (WAIT, FALL)
                                                       or r[slot]["flags"] & ALLOW_INTERRUPT)), None)
    return r["j"] - 1 if r else None


@lru_cache(maxsize=None)
def static_attrs(code: str) -> dict:
    return json.loads((DATA / "gt" / "fighters" / f"{code}.json").read_text(encoding="utf-8"))["attributes"]


@lru_cache(maxsize=1)
def plco() -> dict:
    return json.loads((DATA / "gt" / "common.json").read_text(encoding="utf-8"))["fields"]


def _apply(eng: Engine, players: list[dict]) -> dict:
    rep = Applier(eng, scn.normalize({"name": "live_extra", "stage": STAGE, "players": players})).apply()
    errs = [f"P{p['port']}: {p['error']}" for p in rep["players"] if p["error"]] + rep["warnings"]
    if errs:
        raise RuntimeError("scenario applier: " + "; ".join(errs))
    return rep


def _dummy(x: float = DUMMY_X, facing: int = -1) -> dict:
    return {"port": 2, "character": DUMMY, "x": x, "y": 0, "facing": facing, "state": {"preset": "standing"}}


def _pin_y(ref: FighterRef, y: float) -> list:
    return [("f32", ref.a(f) + 4, y) for f in ("cur_pos", "prev_pos", "coll_cur_pos", "coll_prev_pos",
                                                "coll_last_pos", "coll_x28_vec")]


# ---- landing ------------------------------------------------------------------------------
def measure_landing(eng: Engine, fps: list[int], code: str, names: dict) -> dict:
    ref = FighterRef(eng, fps[0], 0)
    attrs = static_attrs(code)
    term = float(attrs["terminal_velocity"])
    full = Tracer(fps, {0: (AERIAL, 4, 0)})
    small = Tracer(fps, {0: (MINIMAL, 0, 0)})
    eng.load("base")
    _apply(eng, [{"port": 1, "character": code, "x": X0, "y": REF_Y, "facing": 1, "state": {"preset": "airborne"}},
                 _dummy()])
    eng.save("air")
    out: dict = {"stage": STAGE, "dummy": {"code": DUMMY, "x": DUMMY_X},
                 "start": {"x": X0, "state": "Fall", "self_vel_y": -term,
                           "note": "fall at terminal velocity (static attribute) from the height that lands on the wanted frame"},
                 "aerials": {}, "plain": {}}

    def start_writes(h: float, vy: float) -> list:
        return ref.teleport_writes(X0, h) + ref.zero_velocity_writes(0.0, vy)

    def drop(program: list[dict], h: float, n: int, tracer: Tracer = small, vy: float | None = None,
             save: bool = False) -> list[dict]:
        """Fall from (X0, h) at self_vel.y = vy (default -terminal velocity) running `program`;
        save=True keeps the start point as "_drop" for first_actionable."""
        eng.load("air")
        eng.mem(writes=start_writes(h, -term if vy is None else vy))
        if save:
            eng.save("_drop")
        return tracer.run(eng, None, program, n)

    def landing_row(rows: list[dict]) -> int | None:
        return next((r["j"] for r in rows[1:] if not r[0]["air"]), None)

    for aname, pad in AERIALS:
        res: dict = {"input": [pad]}
        try:
            # reference: pinned high, the whole aerial in the air
            eng.load("air")
            eng.mem(writes=start_writes(REF_Y, -term))
            rows = [full.raw(eng, [])[-1]]
            fall_rows = 0
            for t in range(140):
                if t:
                    eng.mem(writes=_pin_y(ref, REF_Y))
                r = full.raw(eng, inputs([pad] if t == 0 else [], 1))[-1]
                rows.append([t + 1] + r[1:])
                m = r[2]
                fall_rows = fall_rows + 1 if m == FALL and t > 2 else 0
                if fall_rows >= 3:
                    break
            ref_rows = full.decode(rows)
            first_fall = next((r["j"] for r in ref_rows[3:] if r[0]["motion"] == FALL), None)
            total = (first_fall - 1) if first_fall else len(ref_rows) - 1
            res["state"] = names.get(ref_rows[1][0]["motion"], ref_rows[1][0]["motion"])
            res["reference"] = {
                "frames": total, "motions": motions(ref_rows, names),
                "cmd_var0_set": _spans([r["j"] for r in ref_rows[1:total + 1] if r[0]["cmd0"]]),
                "hitboxes": hit_windows(ref_rows[1:total + 1]),
                "interrupt_flag_from": next((r["j"] for r in ref_rows[1:] if r[0]["flags"] & ALLOW_INTERRUPT), None),
                "start": {"x": X0, "y": REF_Y, "self_vel_y": -term, "pinned": True},
                "torn_rows": torn(ref_rows)}
            S = [0.0]
            for r in ref_rows[1:]:
                S.append(S[-1] + r[0]["vy"])
            B = [r[0]["ecb_bottom"] for r in ref_rows]

            def window(k: int) -> tuple[float, float]:
                return max(-S[t] - B[t] for t in range(k)), -S[k] - B[k]

            heights: dict[int, float] = {}

            def land_at(k: int) -> tuple[int | None, list[dict], bool]:
                """Start height that lands on aerial frame k (ECB bottom crosses y=0 then)."""
                lo, hi = window(k)
                if hi <= lo + 1e-4:
                    return None, [], False
                a, b = lo - 2 * term, hi + 2 * term
                h = (lo + hi) / 2
                rows_k: list[dict] = []
                for _ in range(6):
                    rows_k = drop([pad], h, k + 4)
                    lk = landing_row(rows_k)
                    tk = [j for j in torn(rows_k) if k - 1 <= j <= k + 1]
                    if lk == k or tk:
                        heights[k] = h
                        return lk, rows_k, bool(tk)
                    if lk is None or lk > k:
                        b = h
                    else:
                        a = h
                    h = (a + b) / 2
                return landing_row(rows_k), rows_k, False

            amap: dict[int, str] = {}
            missed, not_landable, torn_frames = [], [], []
            for k in range(1, min(total + 3, len(ref_rows) - 1)):
                lk, rows_k, was_torn = land_at(k)
                if lk is None and not rows_k:
                    not_landable.append(k)
                    continue
                if was_torn:
                    torn_frames.append(k)
                if lk != k:
                    missed.append([k, lk])
                    continue
                amap[k] = names.get(rows_k[k][0]["motion"], rows_k[k][0]["motion"])
            by_state: dict[str, list[int]] = {}
            for k, s in amap.items():
                by_state.setdefault(s, []).append(k)
            own = {k: s for k, s in amap.items() if k <= total}
            res["landing_map"] = {"frames": [1, max(amap, default=0)],
                                  "states": {s: _spans(ks) for s, ks in by_state.items()},
                                  "auto_cancel": _spans([k for k, s in own.items() if s == "Landing"]),
                                  "laggy": _spans([k for k, s in own.items() if s != "Landing"]),
                                  "after_aerial": {str(k): s for k, s in amap.items() if k > total},
                                  "not_landable_from_terminal_fall": _spans(not_landable), "missed": missed,
                                  "torn": torn_frames,
                                  "agrees_with_cmd_var0": all((s != "Landing") == bool(ref_rows[k][0]["cmd0"])
                                                              for k, s in own.items())}

            def lag_run(k: int, extra: dict[int, dict] | None = None) -> dict:
                program = [pad] + [{}] * (k + 4)
                for f, p in (extra or {}).items():
                    program[f - 1] = {**program[f - 1], **p}
                h = heights[k]
                rows_l = drop(program, h, k + 90, tracer=full, save=True)
                lk = landing_row(rows_l)
                est = state_estimate(rows_l, lk or k)
                fa = first_actionable(eng, "_drop", program, rows_l, lo=(lk or k), hi=(lk or k) + 85, fp=fps[0], est=est)
                return {"landing_frame": lk, "state": names.get(rows_l[lk][0]["motion"]) if lk else None,
                        **actionable_fields(fa, 1, lk),
                        "input": trim(program), "start_y": round(h, 4), "motions": motions(rows_l, names)[:8],
                        "landing_hitboxes": hit_windows([r for r in rows_l if lk and r["j"] >= lk], offset=(lk or 1) - 1),
                        "torn_rows": torn(rows_l)}

            flag_free = [k for k, s in amap.items() if s != "Landing" and k in heights
                         and not any(ref_rows[t][0]["flags"] & ALLOW_INTERRUPT for t in range(max(1, k - 8), k + 1))]
            if flag_free:
                k_lag = flag_free[len(flag_free) // 2]
                res["lag"] = lag_run(k_lag)
                res["l_cancel"] = {**lag_run(k_lag, {k_lag: LR_PRESS}), "press_frame": k_lag}
                if aname == "neutral air" and k_lag > 9:
                    win = {}
                    for d in range(9):
                        program = [pad] + [{}] * (k_lag + 4)
                        program[k_lag - d - 1] = {**program[k_lag - d - 1], **LR_PRESS}
                        rows_w = drop(program, heights[k_lag], k_lag + 60)
                        lk = landing_row(rows_w)
                        w = next((r["j"] for r in rows_w if lk and r["j"] > lk and r[0]["motion"] == WAIT), None)
                        win[str(d)] = (w - lk) if (w and lk == k_lag) else None
                    vals = [v for v in win.values() if v is not None]
                    res["l_cancel_window"] = {
                        "landing_frame": k_lag, "frames_until_wait_by_press_frames_before_landing": win,
                        "short_when_pressed_frames_before_landing":
                            _spans([int(d) for d, v in win.items() if vals and v == min(vals)]) if len(set(vals)) > 1 else None}
            ac = [k for k, s in amap.items() if s == "Landing" and k in heights]
            if ac:
                late = [k for k in ac if res.get("lag") and k > res["lag"]["landing_frame"]]
                res["auto_cancel"] = lag_run((late or ac)[0])
            res["static"] = {"landing_lag": attrs.get({"neutral air": "landingairn_lag", "forward air": "landingairf_lag",
                                                       "back air": "landingairb_lag", "up air": "landingairhi_lag",
                                                       "down air": "landingairlw_lag"}[aname]),
                             "normal_landing_lag": attrs.get("normal_landing_lag"),
                             "source": "data/gt/fighters attributes (ftCo_DatAttrs), evidence only"}
        except Exception as e:  # one odd aerial must not lose the character
            res["error"] = f"{type(e).__name__}: {e}"
        out["aerials"][aname] = res

    # plain landings: no aerial
    try:
        b0 = None
        eng.load("air")
        r0 = full.decode(full.raw(eng, []))[-1]
        b0 = r0[0]["ecb_bottom"]
        for pname, h, vy in (("fall", 15.0, -term), ("slow fall", -b0 + 0.3, -0.4)):
            rows_p = drop([], h, 60, tracer=full, vy=vy, save=True)
            lk = landing_row(rows_p)
            est = state_estimate(rows_p, lk or 0)
            fa = first_actionable(eng, "_drop", [], rows_p, lo=lk, hi=lk + 40, fp=fps[0], est=est) if lk else (None, None)
            out["plain"][pname] = {"start": {"y": round(h, 4), "self_vel_y": vy}, "landing_frame": lk,
                                   "self_vel_y_before": rows_p[lk - 1][0]["vy"] if lk else None,
                                   "state": names.get(rows_p[lk][0]["motion"]) if lk else None,
                                   **actionable_fields(fa, 1, lk),
                                   "motions": motions(rows_p, names)[:6], "torn_rows": torn(rows_p)}
        eng.load("base")
        _apply(eng, [{"port": 1, "character": code, "x": X0, "y": 0, "facing": 1, "state": {"preset": "standing"}}, _dummy()])
        eng.save("ground")
        for pname, program in (("short hop", [{"X": True}]), ("full hop", [{"X": True}] * 10)):
            rows_p = full.run(eng, "ground", program, 150)
            took_off = next((r["j"] for r in rows_p if r[0]["air"]), None)
            lk = next((r["j"] for r in rows_p if took_off and r["j"] > took_off and not r[0]["air"]), None)
            est = state_estimate(rows_p, lk or 0)
            fa = first_actionable(eng, "ground", program, rows_p, lo=lk, hi=lk + 40, fp=fps[0], est=est) if lk else (None, None)
            out["plain"][pname] = {"input": program, "airborne_from": took_off, "landing_frame": lk,
                                   "self_vel_y_before": rows_p[lk - 1][0]["vy"] if lk else None,
                                   "state": names.get(rows_p[lk][0]["motion"]) if lk else None,
                                   **actionable_fields(fa, 1, lk),
                                   "motions": motions(rows_p, names)[:8], "torn_rows": torn(rows_p)}
        out["plain"]["soft_landing_threshold"] = {"self_vel_y": -float(plco().get("x310", 1.0)),
                                                  "rule": "ft_80082B1C: self_vel.y > -PlCo x310 (scaled by model y scale) -> Wait, else Landing"}
    except Exception as e:
        out["plain"]["error"] = f"{type(e).__name__}: {e}"
    return out


# ---- throws -------------------------------------------------------------------------------
def measure_throws(eng: Engine, fps: list[int], code: str, names: dict) -> dict:
    attrs, dattrs = static_attrs(code), static_attrs(DUMMY)
    tr = Tracer(fps, {0: (THROWER, 4, 2), 1: (VICTIM, 0, 0)})
    dnames = motion_names(DUMMY)
    catchwait = next(k for k, v in names.items() if v == "CatchWait")
    out: dict = {"stage": STAGE, "dummy": {"code": DUMMY, "character": scn.CAST[DUMMY], "weight": dattrs["weight"]},
                 "throws": {}}
    grab = None
    for d in GRAB_DISTANCES:
        eng.load("base")
        _apply(eng, [{"port": 1, "character": code, "x": 0, "y": 0, "facing": 1, "state": {"preset": "standing"}},
                     _dummy(x=d, facing=-1)])
        eng.save("throw_base")
        rows = tr.run(eng, None, [{"Z": True}], 80)
        cw = next((r["j"] for r in rows if r[0]["motion"] == catchwait), None)
        if cw:
            grab = {"distance": d, "input": [{"Z": True}], "catchwait_frame": cw, "motions": motions(rows, names)[:6],
                    "dummy_motions": motions(rows, dnames, slot=1)[:6], "torn_rows": torn(rows)}
            break
    if grab is None:
        return {**out, "error": f"no grab reached CatchWait at distances {GRAB_DISTANCES}"}
    out["grab"] = grab
    eng.load("throw_base")
    eng.run(inputs([{"Z": True}], grab["catchwait_frame"]))
    eng.save("catchwait")
    vref = FighterRef(eng, fps[1], 1)
    hud = L.player_slot(1) + L.STATIC_PLAYER["damage_percent"][0]
    mask = int(attrs.get("weight_independent_throws_mask", 0))
    x37c = float(plco().get("x37C", 0.01))
    def outcome(slot: str, pad: dict, pct: int) -> tuple[dict, list[dict]]:
        """One throw from the point saved in `slot` (dummy at pct%): pad on frame 1."""
        rows = tr.run(eng, slot, [pad], 160)
        rel = next((r["j"] for r in rows[1:] if r[0]["victim"] == 0), None)
        dmg = [[r["j"], round(r[1]["percent"] - p[1]["percent"], 2)] for p, r in zip(rows, rows[1:])
               if abs(r[1]["percent"] - p[1]["percent"]) > 1e-4]
        vic = None
        if rel:
            # kb_applied / x1848 are written at release (ftCo_800DDDE4); the damage state's entry
            # stores hitstun = kb x PlCo x154 in mv.co.damage.x0 and the launch speed; one frame of
            # the dummy's own processing (decrement, decay) has run by the release row
            def at(r: dict) -> dict:
                v = r[1]
                return {"frame": r["j"], "state": dnames.get(v["motion"], v["motion"]), "kb_applied": round(v["kb"], 4),
                        "kb_angle": v["kb_angle"], "hitstun": round(v["hitstun"], 3),
                        "kb_velocity": [round(v["kbvx"], 4), round(v["kbvy"], 4)], "airborne": bool(v["air"])}
            vic = {"at_release": at(rows[rel]), "next": at(rows[min(rel + 1, len(rows) - 1)]),
                   "percent_after": round(rows[-1][1]["percent"], 2)}
        est = state_estimate(rows, rel or 1)
        fa = first_actionable(eng, slot, [pad], rows, lo=1, hi=150, fp=fps[0], est=est) if rel else (None, None)
        upto = rows[:fa[1] + 2] if fa[1] is not None else rows
        # the parameters ftCo_800DDDE4 uses are xDF4 at release (some scripts set them late)
        thr = rows[rel][0]["throw"] if rel else rows[1][0]["throw"]
        changed = sorted({r["j"] for p, r in zip(rows, rows[1:]) if r["j"] <= (rel or 0) and r[0]["throw"] != p[0]["throw"]} - {1})
        inv_i, inv_v = hurt_spans(upto)
        res = {"state": names.get(rows[1][0]["motion"]), "release_frame": rel,
               # the script's frame: frozen during hitlag, scaled for weight-dependent throws
               "anim_frame_at_release": round(rows[rel][0]["frame"], 3) if rel else None,
               **actionable_fields(fa, 1),
               "throw": thr[0], "throw_kind1": thr[1], "throw_params_changed_on": changed,
               "script_hitboxes": hit_windows(upto),
               "dummy_percent_before": pct, "dummy_damage_events": dmg, "dummy": vic,
               "thrower_intangible": inv_i, "thrower_invincible": inv_v,
               "motions": motions(rows, names), "dummy_motions": motions(rows, dnames, slot=1)[:10],
               "torn_rows": torn(rows)}
        return res, rows

    for idx, (tname, state, pad) in enumerate(THROWS):
        entry: dict = {"input": [pad], "expected_state": state, "weight_dependent": not (mask >> idx) & 1,
                       "predicted_anim_speed": 1.0 if (mask >> idx) & 1 else round(1.0 / (dattrs["weight"] * x37c), 4),
                       "by_percent": {}}
        out["throws"][tname] = entry
        for pct in THROW_PERCENTS:
            try:
                eng.load("catchwait")
                eng.mem(writes=[("f32", vref.a("x1830_percent"), float(pct)), ("s16", hud, int(pct))])
                eng.save("_throw")
                res, rows = outcome("_throw", pad, pct)
                entry["by_percent"][str(pct)] = res
                carry = next((r["j"] for r in rows if dnames.get(r[1]["motion"], "").startswith("Shouldered")), None)
                if res["release_frame"] is None and carry:
                    # cargo carry (DK's forward throw): the four cargo throws from its first frame
                    eng.load("_throw")
                    eng.run(inputs([pad], carry))
                    eng.save("_cargo")
                    res["carry"] = {"from_frame": carry, "state": names.get(rows[carry][0]["motion"])}
                    for cname, cpad in CARGO_THROWS:
                        cres, _ = outcome("_cargo", cpad, pct)
                        cres["input"] = [cpad]
                        cres["frames"] = f"frame 1 = the input frame, {carry} frames after the forward-throw input"
                        out["throws"].setdefault(f"cargo {cname}", {"input": [cpad], "after": tname, "by_percent": {}})
                        out["throws"][f"cargo {cname}"]["by_percent"][str(pct)] = cres
            except Exception as e:
                entry["by_percent"][str(pct)] = {"error": f"{type(e).__name__}: {e}"}
    try:
        eng.load("catchwait")
        rows = tr.run(eng, None, [{"A": True}], 60)
        dmg = [[r["j"], round(r[1]["percent"] - p[1]["percent"], 2)] for p, r in zip(rows, rows[1:])
               if abs(r[1]["percent"] - p[1]["percent"]) > 1e-4]
        back = next((r["j"] for r in rows[2:] if r[0]["motion"] == catchwait), None)
        out["pummel"] = {"input": [{"A": True}], "state": names.get(rows[1][0]["motion"]), "back_in_catchwait": back,
                         "dummy_damage_events": dmg, "script_hitboxes": hit_windows(rows[:back + 1] if back else rows),
                         "motions": motions(rows, names)[:6], "torn_rows": torn(rows)}
    except Exception as e:
        out["pummel"] = {"error": f"{type(e).__name__}: {e}"}
    return out


# ---- ledge --------------------------------------------------------------------------------
def measure_ledge(eng: Engine, fps: list[int], code: str, names: dict) -> dict:
    geo = stage_geometry(STAGE)
    led = main_ledge(geo, "left")
    ref = FighterRef(eng, fps[0], 0)
    tr = Tracer(fps, {0: (BASIC, 4, 0)})
    out: dict = {"stage": STAGE, "ledge": {"side": "left", "x": led["x"], "y": led["y"]},
                 "positions": "dx = distance from the ledge vertex toward the stage, y = height above it",
                 "options": {}}

    def rel(r: dict) -> dict:
        return {"dx": round(r[0]["x"] - led["x"], 3), "y": round(r[0]["y"] - led["y"], 3)}

    # intangibility from a natural grab
    try:
        eng.load("base")
        _apply(eng, [{"port": 1, "character": code, "x": led["x"] + 25, "y": 40, "facing": 1,
                      "state": {"preset": "airborne"}}, _dummy()])
        eng.save("ledge_air")
        grab = None
        for dx, dy in LEDGE_DROPS:
            eng.load("ledge_air")
            eng.mem(writes=ref.teleport_writes(led["x"] - dx, led["y"] - dy) + ref.zero_velocity_writes(0.0, -0.5)
                    + [("f32", ref.a("facing_dir"), 1.0), ("s32", ref.a("x2064_ledgeCooldown"), 0)])
            rows = tr.run(eng, None, [], 110)
            c = next((r["j"] for r in rows if r[0]["motion"] == CLIFF_CATCH), None)
            if c:
                grab = (dx, dy, c, rows)
                break
        if grab:
            dx, dy, c, rows = grab
            seq = rows[c:]
            hurt = [max(r[0]["hurt_script"], r[0]["hurt_game"]) for r in seq]
            total = next((i for i, h in enumerate(hurt) if h != 2), len(hurt))
            cw = next((r for r in seq if r[0]["motion"] == CLIFF_WAIT), None)
            out["intangibility"] = {
                "input": "none: Fall beside the left ledge, then the engine's CliffCatch", "start": {"dx": -dx, "dy": -dy, "self_vel_y": -0.5},
                "cliffcatch_frames": sum(1 for r in seq if r[0]["motion"] == CLIFF_CATCH),
                "total": total, "intangible": hurt_spans(rows, offset=c - 1)[0],
                "hang_timer_x1990_at_cliffwait": cw[0]["intang"] if cw else None,
                "motions": motions(rows, names, offset=c - 1), "torn_rows": torn(rows, offset=c - 1),
                "frames": "frame 1 = first CliffCatch frame"}
        else:
            out["intangibility"] = {"error": f"no CliffCatch from {LEDGE_DROPS}"}
    except Exception as e:
        out["intangibility"] = {"error": f"{type(e).__name__}: {e}"}

    for pct in LEDGE_PERCENTS:
        try:
            eng.load("base")
            rep = _apply(eng, [{"port": 1, "character": code, "x": led["x"], "y": led["y"] - 10, "facing": 1,
                                "percent": pct, "state": {"preset": "ledge_hang"}, "ledge": {"side": "left"}}, _dummy()])
            slot = f"ledge{pct}"
            eng.save(slot)
            hang = rep["players"][0]["actual"]
        except Exception as e:
            out["options"][f"{pct}%"] = {"error": f"{type(e).__name__}: {e}"}
            continue
        for oname, pad in (("climb", {"StickX": 1.0}), ("attack", {"A": True}), ("roll", LR_PRESS), ("jump", {"X": True})):
            res: dict = {"percent": pct, "hang": hang}
            try:
                for variant, wait in (("immediate", 0), ("late", LEDGE_WAIT)):
                    # stick getups need one neutral CliffWait frame first (ftCo_8009AA0C sets mv.co.cliff.x8)
                    j0 = max(wait, 1) if oname == "climb" else wait
                    program = [{}] * j0 + [pad]
                    rows = tr.run(eng, slot, program, j0 + 150)
                    off = j0  # option frame f = row j0 + f
                    seq = [r for r in rows if r["j"] > j0]
                    intang, invinc = hurt_spans(seq, offset=off)
                    v = {"input": program, "input_frame_after_hang": j0 + 1, "state": names.get(seq[0][0]["motion"]),
                         "intangible": intang, "invincible": invinc, "torn_rows": torn(rows, offset=off)}
                    if variant == "late":
                        est = state_estimate(rows, j0 + 1)
                        fa = first_actionable(eng, slot, program, rows, lo=j0 + 1, hi=j0 + 145, fp=fps[0], est=est)
                        v.update(actionable_fields(fa, 1 - j0))
                        if fa[0] is not None:
                            v["position_at_actionable"] = {**rel(rows[fa[0] + 1]), "airborne": bool(rows[fa[0] + 1][0]["air"])}
                        if fa[1] is not None and fa[1] != fa[0]:
                            v["position_at_continuous"] = {**rel(rows[fa[1] + 1]), "airborne": bool(rows[fa[1] + 1][0]["air"])}
                        v["hitboxes"] = hit_windows(seq, offset=off)
                        v["motions"] = motions(seq, names, offset=off)
                        v["position_end"] = rel(rows[-1])
                    res[variant] = v
                res["state"] = res["late"]["state"]
            except Exception as e:
                res["error"] = f"{type(e).__name__}: {e}"
            out["options"][f"{oname} {pct}%"] = res
    return out


SECTION_FUNCS = {"landing": measure_landing, "throws": measure_throws, "ledge": measure_ledge}


def measure_extra(code: str, sections: list[str], name: str = "live") -> dict:
    """Boot one engine (P1 = code, P2 = DUMMY on STAGE) and measure the requested sections."""
    out: dict = {"code": code, "character": scn.CAST.get(code, code), "measured": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "engine": backend_label()}
    names = motion_names(code)
    with launch_engine(MatchSpec(STAGE, [Slot(code), Slot(DUMMY, color=1)]), name=name, speed=0.0, video="Null") as eng:
        eng.wait_for_match()
        eng.save("base")
        fps = eng.fighter_ptrs()
        for sec in sections:
            t0 = time.time()
            try:
                out[sec] = SECTION_FUNCS[sec](eng, fps, code, names)
            except Exception as e:  # keep the other sections
                out[sec] = {"error": f"{type(e).__name__}: {e}"}
            out[sec]["seconds"] = round(time.time() - t0, 1)
    return out
