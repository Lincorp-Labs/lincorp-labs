"""Real ledgedashes: find every plain ledgedash in the replay frame cache, say what each
achieved (GALINT, or how it failed) and how its inputs went, and rebuild one on the engine to compare it with the best
possible from the same hang and find the nearest input change that reaches it.

    from ssbm.replay import ledgedashes as LD
    recs = corpus.scan("ranked/SHEIK_master-master", LD.detect, char="Sk")      # one record per attempt
    LD.engine_check(att, scene)                                                # rebuild on the sim, vary the inputs

Also the melee MCP tool `ledgedash_review` (ssbm/replay/mcp_ledgedash.py). Ledgedash questions
(deaths after ledgedashes, what consistent players input, shino-stall vs regrab grabs, "was that 17 GALINT") share one
detector, kept here once. (A copy with the in-game lab's
log adds its reps as another source of attempts in the same schema.)

An attempt (as ledgedash_deaths.py / ledgedash_inputs/run.py): CliffWait -> Fall (the drop) -> a midair jump within 30
frames (only Fall between; JumpAerialF/B, or Jigglypuff's / Kirby's JumpAerialF1-F5: every state named JumpAerial*) ->
EscapeAir, or LandingFallSpecial when the dodge lands on its first frame, within 30 frames of the jump (only jump states
between: Puff's slow rise may chain a second jump). Drop -> jump without an air dodge (regrab stalls, jump-ons, aerials) is not one.
  hang     CliffWait frames before the drop (1 = the earliest drop: the drop needs one CliffWait frame with both sticks
           under the line, measured 2026-11-28); d2j = jump - drop, j2a = dodge - jump, d2a = drop -> first actionable frame
  drop     how: "c-stick ..." (C-stick past 0.25 on the drop frame, as the game checks) or "stick down / away / ..."
           (the main stick, relative to the stage); ff = fast fell between the drop and the jump (vy dropped by > 0.5 in
           a frame: a main-stick drop held down fast falls the frame after, measured 2026-11-16)
  angle    the processed stick on the dodge's first frame, degrees below horizontal toward the stage (negative = up);
           None for a neutral dodge (stick under 0.28)
  outcome  within 150 frames of the dodge: made (grounded with intangibility left), made_0 (grounded, none left), regrab
           (CliffCatch), hit (percent rose), died (a dead state, a stock lost, or the game ended), other
  GALINT   intangible frames from the first actionable frame on stage on (the engine's number, ssbm.engine.ledgedash.galint:
           x1990 there): the ledge timer starts at PlCo x49C (30) on CliffWait's first frame (ftCo_8009A804) and counts down
           one a frame, so GALINT = x49C - (actionable - CliffWait's first frame), checked against the replay's hurtbox
           state where the replay has it (hb_ok). galint_h1 = GALINT + hang - 1 (as if dropped on the earliest frame:
           each hang frame costs exactly 1, measured 2026-11-16).
  grab     how the ledge was caught, from the frames before CliffCatch: regrab (left a ledge state within 90 frames),
           from stage (grounded within 90 frames, the quick grab: carried ECB bottom 0), offstage; ", up-B" when an up-B
           state came in between; grab_from = the state on the frame before the catch (Sheik: SpecialAirHiStart_0 = Sami
           stall, SpecialAirHiStart_1 = Shino stall).
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..config import DATA

STAGE_BY_ID = {2: "FOD", 3: "PS", 8: "YS", 28: "DL", 31: "BF", 32: "FD"}
CATCH, WAIT, FALL, JUMPS, ESCAPE_AIR, LAND_FS = 252, 253, 29, (27, 28), 236, 43
BX, BY, BL, BR = 0x0400, 0x0800, 0x0040, 0x0020
CLIFF = set(range(252, 264))
DEADZONE = 0.28
REF_DIR = DATA / "analysis" / "ledgedash_review"


@lru_cache(maxsize=1)
def ledge_timer() -> int:
    """PlCo x49C: the ledge intangibility CliffWait starts (30), from data/gt/common.json (python -m ssbm.gt.common)."""
    d = json.loads((DATA / "gt" / "common.json").read_text(encoding="utf-8"))
    return int(d["fields"]["x49C"])


def _dir(x: float, y: float, t: int) -> str:
    """Stick direction relative to the stage (t = +1 when the stage is to the right)."""
    if math.hypot(x, y) < 0.3:
        return "neutral"
    a = math.degrees(math.atan2(y, x * t))   # 0 toward the stage, 180 away, -90 down
    if -112.5 <= a <= -67.5:
        return "down"
    if a <= -157.5 or a >= 157.5:
        return "away"
    if -157.5 < a < -112.5:
        return "down-away"
    if -67.5 < a < -22.5:
        return "down-toward"
    if 67.5 <= a <= 112.5:
        return "up"
    return "toward" if abs(a) < 67.5 else "up-away"


def _grab(st, air, names, c: int, jumps) -> tuple[str, str]:
    prev = int(st[c - 1]) if c > 0 else -1
    upb = jumped = False
    kind = "offstage"
    for g in range(c - 1, max(-1, c - 91), -1):
        s = int(st[g])
        if s in CLIFF:
            kind = "regrab"
            break
        if air[g] == 0:
            kind = "from stage"
            break
        nm = names.get(s, "")
        if nm.startswith(("SpecialAirHi", "SpecialHi")):
            upb = True
        if s in jumps:
            jumped = True
    if kind == "from stage" and jumped:
        kind = "jump from stage"
    return kind + (", up-B" if upb else ""), names.get(prev, str(prev))


def detect(g) -> list[dict]:
    """Every plain ledgedash attempt of the focus player (g.me) in one cached game (corpus.Game); module level so
    corpus.scan can pickle it."""
    from . import corpus as C
    p = g.me
    if p is None:
        return []
    st = g.post(p, "action_state").astype(np.int64)
    n = len(st)
    drops = np.nonzero((st[1:] == FALL) & (st[:-1] == WAIT))[0] + 1
    if not len(drops):
        return []
    x, y = g.post(p, "x"), g.post(p, "y")
    air = g.post(p, "airborne")
    vy = g.post(p, "self_vy")
    pct, stocks = g.post(p, "percent"), g.post(p, "stocks")
    hb = g.post(p, "hurtbox_state")
    jx, jy = g.pre(p, "joy_x"), g.pre(p, "joy_y")
    cx, cy = g.pre(p, "cstick_x"), g.pre(p, "cstick_y")
    pb = g.pre(p, "physical_buttons")
    pb = np.nan_to_num(pb).astype(np.int64)
    present = g.present(p)
    names = C.state_names(g.char(p))
    jumps = set(C.ids(g.char(p), "JumpAerial", prefix=True))   # Puff / Kirby: JumpAerialF1-F5 too (each midair jump)
    stage = STAGE_BY_ID.get(g.stage, str(g.stage))
    T = ledge_timer()
    out = []
    for d in drops.tolist():
        w0 = d
        while w0 > 0 and st[w0 - 1] == WAIT:
            w0 -= 1
        hang = d - w0
        c = w0
        while c > 0 and st[c - 1] == CATCH:
            c -= 1
        j = next((k for k in range(d + 1, min(n, d + 31)) if st[k] in jumps), None)
        if j is None or any(st[k] != FALL for k in range(d, j)):
            continue
        a = next((k for k in range(j + 1, min(n, j + 31)) if st[k] in (ESCAPE_AIR, LAND_FS)), None)
        if a is None or any(st[k] not in jumps for k in range(j, a)):
            continue
        t = -1 if x[w0] > 0 else 1                      # toward the stage
        cdrop = math.hypot(cx[d], cy[d]) >= 0.25 if cx[d] == cx[d] else False
        drop = ("c-stick " + _dir(cx[d], cy[d], t)) if cdrop else ("stick " + _dir(jx[d], jy[d], t))
        ff = any(vy[k] - vy[k - 1] < -0.5 for k in range(d + 1, j))
        newb = lambda k, m: bool(pb[k] & m) and not bool(pb[k - 1] & m)
        jump_by = "X" if newb(j, BX) else "Y" if newb(j, BY) else "stick up" if jy[j] > 0.6 else "held"
        dodge_by = "L" if newb(a, BL) else "R" if newb(a, BR) else "analog"
        sx, sy = float(jx[a]) * t, float(jy[a])
        angle = round(math.degrees(math.atan2(-sy, sx)), 1) if math.hypot(sx, sy) >= DEADZONE else None
        drift = float(np.nanmean(jx[j:a] * t)) if a > j else 0.0
        outcome, act = "other", None
        for k in range(a, min(n + 1, a + 151)):
            if k >= n or not present[k]:
                outcome = "died"
                break
            s = st[k]
            if s <= 10 or stocks[k] < stocks[a]:
                outcome = "died"
                break
            if s == CATCH:
                outcome = "regrab"
                break
            if pct[k] > pct[a] + 0.5:
                outcome = "hit"
                break
            if air[k] == 0:
                act = k
                while act < n - 1 and st[act] == LAND_FS:
                    act += 1
                break
        rec = {"stage": stage, "side": "left" if t > 0 else "right", "hang": hang, "drop": drop, "ff": ff,
               "d2j": j - d, "jump_by": jump_by, "jump_x": round(float(jx[j]) * t, 3), "drift": round(drift, 3),
               "j2a": a - j, "dodge_by": dodge_by, "angle": angle, "stick": [round(sx, 4), round(sy, 4)],
               "dodge_x": round(float(x[a] - x[w0]) * t, 2), "dodge_y": round(float(y[a]), 2),
               "land0": bool(st[a] == LAND_FS)}
        if act is not None:
            gal = max(0, T - (act - w0))
            rec.update(outcome="made" if gal > 0 else "made_0", galint=gal, galint_h1=gal + hang - 1 if gal else 0,
                       d2a=act - d)
            h = hb[act]
            if h == h:                                   # the replay has the hurtbox state: intangible iff GALINT > 0
                rec["hb_ok"] = bool((int(h) != 0) == (gal > 0))
        else:
            rec.update(outcome=outcome, galint=None, galint_h1=None, d2a=None)
        rec["grab"], rec["grab_from"] = _grab(st, air, names, c, jumps)
        rec.update(_game=Path(g.path).name, _clock=g.clock(d), _frame=int(g.frame(w0)), _port=p, _char=g.char(p),
                   _opp=g.char(g.opp) if g.opp is not None else None, _w0=w0)
        out.append(rec)
    return out


# ---- the engine: rebuild an attempt, the best possible, the nearest change -------------------------------------------
def best_reference(char: str, stage: str, grab: str = "fall", side: str = "left", backend: str | None = None,
                   scene=None) -> dict:
    """ssbm.engine.ledgedash.search for (char, stage, grab), cached in data/analysis/ledgedash_review/ (about a minute
    on the sim the first time)."""
    from ..engine import ledgedash as E
    stage = E.stage_code(stage)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    f = REF_DIR / f"best_{char}_{stage}_{grab}_{side}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    own = scene is None
    sc = scene or _new_scene(char, stage, backend)
    try:
        r = E.search(sc, side, grab)
    finally:
        if own:
            sc.close()
    r["hang"].pop("states", None)
    f.write_text(json.dumps(r, indent=1), encoding="utf-8")
    return r


def _new_scene(char, stage, backend=None):
    """A Scene with the fighter as p1; one retry (a sim worker launched next to several others once exited at start)."""
    from ..engine.quick import Scene
    try:
        return Scene(char, "Fx", stage=stage, backend=backend, name=f"ldreview-{char}-{stage}")
    except Exception:  # noqa: BLE001
        return Scene(char, "Fx", stage=stage, backend=backend, name=f"ldreview-{char}-{stage}-2")


def _pad_stick(x: float, y: float, t: int) -> dict:
    """Processed stick (x toward the stage, y) -> engine pad floats that reproduce it (pad.stick: raw = round(80 v))."""
    from ..engine.pad import stick
    return stick(x * t, y)


def replay_inputs(set_name: str, att: dict) -> list[dict]:
    """The recorded pads of a replay attempt from CliffWait's first frame (index _w0) to 60 frames after the dodge:
    main stick and C-stick every frame, X on the jump frame, R on the dodge frame (whatever the real buttons)."""
    from . import corpus as C
    from ..engine.pad import cstick, stick
    idx = C.load_index(set_name)
    path, meta = next((p, m) for p, m in idx.items() if Path(p).name == att["_game"])
    g = C.Game(set_name, path, meta)
    g.me = att["_port"]
    try:
        p, w0 = g.me, att["_w0"]
        jx, jy, cx, cy = (np.nan_to_num(g.pre(p, k)) for k in ("joy_x", "joy_y", "cstick_x", "cstick_y"))
        d = w0 + att["hang"]
        j, a = d + att["d2j"], d + att["d2j"] + att["j2a"]
        out = []
        for k in range(w0, min(g.n, a + 61)):
            pad = {} if k < d else {**stick(float(jx[k]), float(jy[k])), **cstick(float(cx[k]), float(cy[k]))}
            if k == j:
                pad["X"] = True
            if k == a:
                pad["R"] = True
            out.append({"pad": {kk: v for kk, v in pad.items() if v}, "frames": 1})
        return out
    finally:
        g.close()


FIELDS = ["motion", "x", "y", "airborne", "intang", "hurt", "iasa", "ecb_bot_rel", "ecb_lock", "percent"]


def run_outcome(rows: list[dict]) -> dict:
    """An engine run of a ledgedash program -> outcome, GALINT (ssbm.engine.ledgedash.galint), and where the dodge
    started. Rows from the hang key: row r+1 is the state after program frame r (row 1 = CliffWait's first frame)."""
    from ..engine.ledgedash import galint
    g, at = galint(rows)
    seqm = [r["p1"]["motion"] for r in rows]
    dodge = next((k for k, m in enumerate(seqm) if m in (ESCAPE_AIR, LAND_FS)), None)
    out = {"galint": g, "actionable_row": at}
    if g is None:
        if CATCH in seqm[3:]:
            out["outcome"] = "regrab"
        elif any(m <= 10 for m in seqm) or rows[-1]["p1"]["y"] < -30:
            out["outcome"] = "died"
        else:
            out["outcome"] = "other"
    else:
        out["outcome"] = "made" if g > 0 else "made_0"
    if dodge is not None:
        out["dodge_y"] = round(rows[dodge]["p1"]["y"], 2)
    return out


def _with_dodge(prog_rows: list[dict], shift: int, angle: float | None, t: int, jump_shift: int = 0) -> list[dict]:
    """A per-frame program (one {"pad", "frames": 1} per frame) with the jump moved jump_shift frames and the dodge
    `shift` frames (both keep the frames between as recorded), the dodge's stick the played one (angle None) or the rim
    at `angle`."""
    rows = [dict(s["pad"]) for s in prog_rows]
    a = next(k for k, p in enumerate(rows) if p.get("R"))
    j = next(k for k, p in enumerate(rows) if p.get("X"))
    played = {k: v for k, v in rows[a].items() if k in ("StickX", "StickY")}   # the dodge's own stick
    rows[a].pop("R", None)
    if jump_shift:
        rows[j].pop("X", None)
        j2 = j + jump_shift
        rows[j2]["X"] = True
    na = a + shift + jump_shift
    pad = rows[na]
    pad.pop("StickX", None)
    pad.pop("StickY", None)
    if angle is not None:
        r = math.radians(angle)
        pad.update(_pad_stick(math.cos(r), -math.sin(r), t))
    else:
        pad.update(played)
    pad["R"] = True
    return [{"pad": {k: v for k, v in p.items() if v}, "frames": 1} for p in rows]


def _flat(prog: list[dict]) -> list[dict]:
    out = []
    for s in prog:
        out += [{"pad": dict(s["pad"]), "frames": 1}] + [{"pad": {kk: v for kk, v in s["pad"].items()
                                                                   if kk not in ("X", "R", "L", "Y")}, "frames": 1}
                                                          for _ in range(s["frames"] - 1)]
    return out


ANGLES = tuple(range(-40, 81, 5))
SHIFTS = (-2, -1, 0, 1, 2, 3, 4, 5, 6)


def engine_check(att: dict, prog: list[dict], scene, grab: str = "fall", bottom: float | None = None,
                 ref: dict | None = None) -> dict:
    """Rebuild an attempt on the engine from a hang on its stage and side (`grab` / `bottom` as ssbm.engine.ledgedash:
    the replay does not say what ECB the real hang carried) and play its inputs; then vary the dodge frame (-2..+6, or
    back to a frame before the best's dodge when the played one was later: Puff's real dodges sit ~6 late) and
    angle (-40..80 by 5) with the jump as played and on the frame after the drop, and the hang analytically (each frame
    costs exactly 1). Returns the rebuilt outcome, the best variant, the nearest change that makes it / reaches the
    best, and a verdict (timing / angle / drop or jump timing / hang) for what cost it."""
    from ..engine import ledgedash as E
    t = 1 if att["side"] == "left" else -1
    key, hang, _ = E._hang(scene, att["side"], grab, bottom)
    flat = _flat(prog)
    run = lambda p: run_outcome(scene.run(key, p1=p, n=len(p) + 2, fields=FIELDS))
    base = run(flat)
    res = {}
    a_ang = att.get("angle")
    has_jump = any(s["pad"].get("X") for s in flat) and any(s["pad"].get("R") for s in flat)
    if not has_jump:
        return {"hang": hang, "rebuilt": base, "note": "no jump and dodge in the inputs: nothing to vary"}
    jshifts = (0,) if att.get("d2j", 1) <= 1 else (0, 1 - att["d2j"])
    lo = SHIFTS[0]          # reach back to one frame before the best's dodge when the played one was much later
    if ref and (ref.get("best") or {}).get("airdodge_after_jump") and att.get("j2a"):
        lo = min(lo, ref["best"]["airdodge_after_jump"] - att["j2a"] - 1)
    for js in jshifts:
        for sh in range(lo, SHIFTS[-1] + 1):
            for ang in (None,) + ANGLES:
                try:
                    p = _with_dodge(flat, sh, ang, t, js)
                except IndexError:
                    continue
                if att.get("j2a", 99) + sh < 1:
                    continue
                res[(js, sh, ang)] = run(p)
    h = max(0, att["hang"] - 1)
    if base["galint"]:
        base["galint_hang1"] = base["galint"] + h      # as if dropped on the earliest frame (each hang frame costs 1)

    def cost(k):
        js, sh, ang = k
        da = 0 if ang is None else abs(ang - (a_ang if a_ang is not None else 0)) / 10
        return abs(sh) + da + (1.5 if js else 0)

    def desc(k, r):
        js, sh, ang = k
        parts = []
        if js:
            parts.append(f"jump on the frame after the drop ({-js} earlier)")
        if sh:
            parts.append(f"dodge {abs(sh)} frame{'s' if abs(sh) > 1 else ''} {'later' if sh > 0 else 'earlier'}")
        if ang is not None and ang != a_ang:
            parts.append(f"angle {ang} (was {a_ang})")
        return {"change": ", ".join(parts) or "as played", "galint": r["galint"], "outcome": r["outcome"],
                "galint_hang1": (r["galint"] + h) if r["galint"] else r["galint"]}

    made = {k: r for k, r in res.items() if (r["galint"] or 0) > 0}
    lands = {k: r for k, r in res.items() if r["galint"] is not None}      # on stage, intangible or not
    out = {"hang": {k: hang[k] for k in ("x", "y", "carried_ecb_bottom")}, "grab": grab if bottom is None else
           f"{grab}, bottom {bottom}", "rebuilt": base, "variants": len(res)}
    if "outcome" in att:
        out["matches_record"] = base["outcome"] == att["outcome"].rstrip("?") and (
            att.get("galint") is None or base["galint"] == att.get("galint"))
    if made:
        top = max(r["galint"] for r in made.values())
        kb = min((k for k, r in made.items() if r["galint"] == top), key=cost)
        out["best_variant"] = desc(kb, made[kb])
        better = [k for k, r in made.items() if r["galint"] > (base["galint"] or 0)]
        if better:
            kn = min(better, key=cost)
            out["nearest_gain"] = desc(kn, made[kn])
    if base["galint"] is None and lands:
        # a failure (died / regrab): what lands at all. A fix at the played dodge frame by angle alone (within 20 deg)
        # = angle; one at the played angle by dodge timing alone = timing; the smaller change wins when both work
        kf = min(lands, key=cost)
        out["nearest_fix"] = desc(kf, lands[kf])
        # (an up-toward dodge that rescues a dodge from below the stage counts as timing:
        # from there every angle from flat down dies, so the angle was not the mistake)
        same_t = [k for k in lands if k[0] == 0 and k[1] == 0 and k[2] is not None and a_ang is not None
                  and abs(k[2] - a_ang) <= 20 and (k[2] >= 0 or a_ang < 0)]
        same_a = [k for k in lands if k[0] == 0 and k[1] != 0 and (k[2] is None or k[2] == a_ang)]
        if same_t and (not same_a or min(map(cost, same_t)) <= min(map(cost, same_a))):
            out["verdict"] = "angle"
        elif same_a:
            out["verdict"] = "timing"
        elif any(k[0] for k in lands):
            out["verdict"] = "jump timing"
        else:
            out["verdict"] = "angle and timing"
        out["lands_at_played_frame"] = sorted({k[2] for k in lands if k[0] == 0 and k[1] == 0 and k[2] is not None})
        out["lands_at_played_angle"] = sorted({k[1] for k in same_a})
    if ref and ref.get("galint") is not None:
        out["best_possible"] = {"galint": ref["galint"], **{k: ref["best"][k] for k in
                                ("jump_after_drop", "airdodge_after_jump", "angle_deg_down", "drift")}}
        if base["galint"] is not None:
            out["short_of_best"] = ref["galint"] - base["galint"]
            out["of_which_hang"] = h
    return out
