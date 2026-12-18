"""On-shield frame advantage, measured in the engine, across the cast.

Per attacker move: the normals, and the aerials short-hopped, fast-fallen at the apex and
L-cancelled just before landing (or auto-cancelled, when the timing lands that way), over a grid
of spacings and (aerials) the frame after leaving the ground the aerial comes out. Each variant is
played five times against a defender standing at x 0 on Final Destination, facing the attacker,
holding a full shield:

  1. the attacker holds shield after the move (for an aerial the press is its L-cancel) and the
     defender only holds shield: whether the move reaches the shield, its hits (each entry into
     shield stun, GuardSetOff), and the attacker's first frame with its own shield up (found by
     trying: interrupt windows are per move, Marth's down tilt allows attacks well before shield);
  2. and 3. the attacker mashes jump instead, one run per frame parity (an aerial L-cancels and
     mashes once landed): its first jump frame (a jump-cancelled shine is free long before shield);
  4. and 5. the attacker holds shield and the defender mashes jump out of shield, one run per
     parity, so the earlier first jump frame (KneeBend) is the defender's true first free frame.

advantage = defender's first jump frame - the attacker's first frame with shield or jump, whichever
comes first: positive, the attacker can act that many frames before the defender can start
anything; negative, the defender starts an out-of-shield option that many frames before the
attacker can do anything. A multi-hit move whose stun ends between hits shows the gap (the defender
jumps between the hits).

Shield stun (ftCo_Guard.c ftCo_80092F2C): 1.5 x damage x (1 - (ls x 0.65 + 0.05)) + 2 frames after
hitlag, ls the analog press (1 at a full press: 0.45 x damage + 2), the same for every defender, so
the reference defender (Fox) only decides whether a move reaches the shield.

CLI: python -m ssbm.analysis.shield_safety advantage --attacker Fx [--defender Fx] [--workers 6]
     python -m ssbm.analysis.shield_safety punish --attacker Fx --defender Ms     (after advantage)
     python -m ssbm.analysis.shield_safety stale --attacker Fx    (shield stun and advantage with the move
         0-3 times in the stale queue; --attacker all --attackers ... for several)
     python -m ssbm.analysis.shield_safety modes --attacker Fx|all   (full / light / powershield)
     python -m ssbm.analysis.shield_safety matrix [--attackers Fx,Fc,..] [--defenders ..] [--workers 4]
         (every pair, each attacker once its table exists: runs beside a `cast`)
     python -m ssbm.analysis.shield_safety cast [--workers 6]       (every character's table)
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .. import scenario as scn
from ..config import DATA, write_atomic
from ..engine.pad import stick
from ..engine.pool import GROUND_ACTIONABLE, GUARD, MS, SHIELD, SHIELD_STUN, EnginePool, Program, cond, split, trace_ops

OUT = DATA / "analysis" / "shield"
STAGE = "GrNLa.dat"
# top tier first; Ice Climbers left out (Nana)
CAST = ["Fx", "Fc", "Ms", "Ca", "Pe", "Pr", "Sk", "Ss", "Pk", "Lg", "Ys", "Gn", "Dr", "Mr", "Cl", "Lk", "Dk", "Gw",
        "Kb", "Kp", "Ns", "Mt", "Pc", "Zd", "Fe"]
KNEEBEND = MS["ftCo_MS_KneeBend"]
AIR_ATTACK = sorted({MS[n] for n in MS if n.startswith("ftCo_MS_AttackAir")})
LANDING_AIR = {MS[n] for n in MS if n.startswith("ftCo_MS_LandingAir")}
LANDING = MS["ftCo_MS_Landing"]
GROUND = {"jab": [{"pad": {"A": True}, "frames": 1}],
          "forward tilt": [{"pad": {**stick(0.5, 0.0), "A": True}, "frames": 1}],
          "up tilt": [{"pad": {**stick(0.0, 0.5), "A": True}, "frames": 1}],
          "down tilt": [{"pad": {**stick(0.0, -0.5), "A": True}, "frames": 1}],
          "forward smash": [{"pad": {"CStickX": 1.0}, "frames": 1}],
          "up smash": [{"pad": {"CStickY": 1.0}, "frames": 1}],
          "down smash": [{"pad": {"CStickY": -1.0}, "frames": 1}],
          "dash attack": [{"pad": stick(1.0, 0.0), "frames": 4}, {"pad": {**stick(1.0, 0.0), "A": True}, "frames": 1}]}
SPECIALS = {"Fx": {"shine": [{"pad": {"B": True, **stick(0.0, -1.0)}, "frames": 1}]},
            "Fc": {"shine": [{"pad": {"B": True, **stick(0.0, -1.0)}, "frames": 1}]}}
AERIALS = {"nair": {"A": True}, "fair": {"CStickX": 1.0}, "bair": {"CStickX": -1.0}, "uair": {"CStickY": 1.0},
           "dair": {"CStickY": -1.0}}
GROUND_SPACING = (6.0, 10.0, 14.0, 18.0, 22.0, 26.0, 30.0)
AIR_SPACING = (4.0, 8.0, 12.0, 16.0, 20.0, 24.0)
AIR_TIMING = (0, 3, 6, 9, 12, 15, 18, 21, 24)    # the whole short hop, floaty characters too
HORIZON = 110
HOLD = {"pad": SHIELD, "frames": HORIZON}
GRID = {"ground_spacing": GROUND_SPACING, "air_spacing": AIR_SPACING, "air_timing": AIR_TIMING, "refine": 2}


def aerial_steps(aerial: str, k: int) -> list[dict]:
    """Short hop, the aerial k frames after leaving the ground, fast fall at the apex, and the wait
    until it is about to land during the aerial (or has landed: if the aerial ends in the air, the
    L-cancel press would air dodge, so it waits for the landing)."""
    sh = [{"pad": {"X": True}, "frames": 1}, {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15}]
    wait = [{"pad": {}, "frames": k}] if k else []
    ff = [{"pad": {}, "until": [cond("self", "vy", "le", 0.0)], "max": 40}, {"pad": stick(0.0, -1.0), "frames": 1}]
    near = {"pad": {}, "until_any": [[cond("self", "y", "le", 4.0), cond("self", "motion", "in", AIR_ATTACK)],
                                     [cond("self", "airborne", "eq", 0)]], "max": 60}
    pad = {"CStickX": 1.0} if aerial == "bair" else AERIALS[aerial]     # bair is done facing -x: c-stick +x
    return sh + wait + [{"pad": pad, "frames": 1}] + ff + [near]


def after_move(aerial: bool) -> dict[str, list[dict]]:
    """What the attacker does once the move is out: hold shield (for an aerial the press is also its
    L-cancel), or mash jump on one frame parity (an aerial L-cancels first and mashes once landed,
    or it would double jump)."""
    jump_a, jump_b = {"pads": [{"X": True}, {}], "frames": HORIZON}, {"pads": [{}, {"X": True}], "frames": HORIZON}
    if aerial:
        landed = [{"pad": SHIELD, "frames": 1}, {"pad": {}, "until": [cond("self", "airborne", "eq", 0)], "max": 40}]
        return {"shield": [HOLD], "jump a": landed + [jump_a], "jump b": landed + [jump_b]}
    return {"shield": [HOLD], "jump a": [jump_a], "jump b": [jump_b]}


def variants(attacker: str) -> list[tuple[dict, list[dict], int]]:
    """(description, the attacker's move steps, its facing): bair is done facing away from the
    shield. description["aerial"] says which after_move applies."""
    out = []
    moves = dict(GROUND)
    moves.update(SPECIALS.get(attacker, {}))
    for name, steps in moves.items():
        for d in GROUND_SPACING:
            out.append(({"move": name, "spacing": d, "aerial": False}, steps, 1))
    for a in AERIALS:
        for d in AIR_SPACING:
            for k in AIR_TIMING:
                out.append(({"move": a, "spacing": d, "aerial_frame": k, "aerial": True}, aerial_steps(a, k), -1 if a == "bair" else 1))
    return out


def defender_programs() -> dict[str, list[dict]]:
    stun = {"pad": SHIELD, "until": [cond("self", "motion", "eq", SHIELD_STUN)], "max": HORIZON}
    jump = {**SHIELD, "X": True}
    return {"hold": [{"pad": SHIELD, "frames": HORIZON}],
            "jump a": [stun, {"pads": [jump, SHIELD], "frames": HORIZON}],
            "jump b": [stun, {"pads": [SHIELD, jump], "frames": HORIZON}]}


def _first_jump(runs: list, after: int) -> int | None:
    js = [next((x["j"] for x in r if x["j"] > after and x["motion"] == KNEEBEND), None) for r in runs]
    js = [j for j in js if j is not None]
    return min(js) if js else None


def _measure(rr: dict) -> dict:
    """From the five runs of one variant: (attacker after-move, defender) -> [attacker, defender]."""
    a, d = rr[("shield", "hold")]
    hits = [x["j"] for i, x in enumerate(d) if x["motion"] == SHIELD_STUN and (i == 0 or d[i - 1]["motion"] != SHIELD_STUN)]
    if not hits or len(rr) < len(PAIRS):
        return {"hit": False}
    start = a[0]["j"]
    shield = next((x["j"] for x in a if x["j"] > hits[0] and x["motion"] in GUARD), None)
    a_jump = _first_jump([rr[("jump a", "hold")][0], rr[("jump b", "hold")][0]], hits[0])
    acts = [v for v in (shield, a_jump) if v is not None]
    a_free = min(acts) if acts else None
    stun_end = next((x["j"] for x in d if x["j"] > hits[-1] and x["motion"] != SHIELD_STUN), None)
    d_jump = _first_jump([rr[("shield", "jump a")][1], rr[("shield", "jump b")][1]], hits[0])
    landing = next((x for x in a if x["j"] > hits[0] and x["motion"] in LANDING_AIR | {LANDING}), None)
    land_kind = None
    if landing is not None:
        n = sum(1 for x in a if x["j"] >= landing["j"] and x["motion"] == landing["motion"])
        land_kind = f"{'L-cancelled / lagged' if landing['motion'] in LANDING_AIR else 'auto-cancel'} ({n} frames)"
    rel = lambda v: (v - start) if v is not None else None
    return {"hit": True, "hits": len(hits), "first_hit": rel(hits[0]), "last_hit": rel(hits[-1]),
            "stun_after_last_hit": (stun_end - hits[-1]) if stun_end else None,
            "defender_first_jump": rel(d_jump), "attacker_shield": rel(shield), "attacker_jump": rel(a_jump),
            "attacker_free_by": None if a_free is None else ("shield" if a_free == shield else "jump"),
            "advantage": (d_jump - a_free) if (d_jump is not None and a_free is not None) else None,
            # the defender holding shield through every hit, out the frame the last stun ends (single
            # hits: its first jump comes exactly then)
            "advantage_after_last_hit": (stun_end - a_free) if (stun_end is not None and a_free is not None) else None,
            "landing": land_kind}


def _scenario(attacker: str, defender: str, d: float, facing: int) -> dict:
    return scn.normalize({"name": f"shield {attacker} on {defender}", "stage": STAGE, "players": [
        {"port": 1, "character": attacker, "x": -d, "y": 0.0, "facing": facing, "percent": 0, "state": {"preset": "standing"}},
        {"port": 2, "character": defender, "x": 0.0, "y": 0.0, "facing": -1, "percent": 0, "state": {"preset": "shield"}}]})


PAIRS = [("shield", "hold"), ("shield", "jump a"), ("shield", "jump b"), ("jump a", "hold"), ("jump b", "hold")]


def _play(pool, ops, batch: list, root: str) -> dict:
    """The runs of each variant in batch [(index, variant)] from the root; index -> runs. First the
    attacker holding shield against a held shield (does it reach the shield at all?), then the four
    jump runs only for the variants that did."""
    defs = defender_programs()

    def runs_of(items, pairs):
        br = []
        for i, v in items:
            after = after_move(v[0]["aerial"])
            br += [((i, an, dn), {0: Program(an, "attack", {}, steps=v[1] + after[an]), 1: Program(dn, "defend", {}, steps=defs[dn])})
                   for an, dn in pairs]
        got: dict = {}
        for (i, an, dn), tr in pool.run(br, HORIZON, ops, root=root):
            got.setdefault(i, {})[(an, dn)] = split(tr, 2)
        return got

    runs = runs_of(batch, PAIRS[:1])
    hit = [(i, v) for i, v in batch if any(x["motion"] == SHIELD_STUN for x in runs[i][PAIRS[0]][1])]
    for i, rr in runs_of(hit, PAIRS[1:]).items():
        runs[i].update(rr)
    return runs


def refinements(done: list) -> list:
    """Neighbours of each move's best variant (by advantage after the last hit): aerial timings
    k-2..k+2 and spacings +-2, grounded spacings +-1, +-2, +-3, not tried yet."""
    best: dict = {}
    for v, r in done:
        a = r.get("advantage_after_last_hit")
        if r.get("hit") and a is not None and (v[0]["move"] not in best or a > best[v[0]["move"]][1]):
            best[v[0]["move"]] = (v, a)
    seen = {(v[0]["move"], v[0]["spacing"], v[0].get("aerial_frame")) for v, _r in done}
    out = []
    for move, (v, _a) in best.items():
        d0, k0 = v[0]["spacing"], v[0].get("aerial_frame")
        if v[0]["aerial"]:
            # timings around the best, and spacings out past it in half units: the farther out, the
            # later the descending hitbox meets the shield (best: on the last airborne frame)
            cands = [(d0 + dd, k0 + dk) for dd in (-2.0, 0.0, 2.0) for dk in (-2, -1, 0, 1, 2) if k0 + dk >= 0]
            cands += [(d0 + 0.5 * n, k0 + dk) for n in range(1, 9) for dk in (-1, 0, 1) if k0 + dk >= 0]
        else:
            cands = [(d0 + dd, None) for dd in (-3.0, -2.0, -1.0, 1.0, 2.0, 3.0)]
        for d, k in cands:
            if d < 2.0 or (move, d, k) in seen:
                continue
            seen.add((move, d, k))
            if v[0]["aerial"]:
                out.append(({"move": move, "spacing": d, "aerial_frame": k, "aerial": True}, aerial_steps(move, k), v[2]))
            else:
                out.append(({"move": move, "spacing": d, "aerial": False}, v[1], v[2]))
    return out


def advantage(attacker: str, defender: str = "Fx", workers: int = 6, progress=print) -> dict:
    t0 = time.time()
    vs = variants(attacker)
    setups = sorted({(v[2], v[0]["spacing"]) for v in vs})
    res = {}
    with EnginePool(_scenario(attacker, defender, setups[0][1], setups[0][0]), workers) as pool:
        ops = trace_ops(pool.engines[0], [0, 1])
        for facing, d in setups:
            root = f"f{facing}d{d:g}"
            pool.add_scenario_root(root, _scenario(attacker, defender, d, facing))
            batch = [(i, v) for i, v in enumerate(vs) if v[2] == facing and v[0]["spacing"] == d]
            for i, rr in _play(pool, ops, batch, root).items():
                res[i] = {**{k: v for k, v in vs[i][0].items() if k != "aerial"}, **_measure(rr)}
            pool.drop_root(root)
        progress(f"  {attacker}: {len(res)} variants, {time.time() - t0:.0f}s")
        # refine: the coarse grid rarely lands the hit on the last airborne frame or a hitbox's last
        # active frame; try the neighbours of each move's best variant
        extra = refinements([(vs[i], res[i]) for i in res])
        if extra:
            base = len(vs)
            vs = vs + extra
            for facing, d in sorted({(v[2], v[0]["spacing"]) for v in extra}):
                root = f"f{facing}d{d:g}"
                pool.add_scenario_root(root, _scenario(attacker, defender, d, facing))
                batch = [(i, v) for i, v in enumerate(vs) if i >= base and v[2] == facing and v[0]["spacing"] == d]
                for i, rr in _play(pool, ops, batch, root).items():
                    res[i] = {**{k: v for k, v in vs[i][0].items() if k != "aerial"}, **_measure(rr)}
                pool.drop_root(root)
            progress(f"  {attacker}: refined with {len(extra)} variants, {time.time() - t0:.0f}s")
    rows = [res[i] for i in sorted(res)]
    out = {"attacker": attacker, "defender": defender, "stage": STAGE, "seconds": round(time.time() - t0, 1),
           "grid": GRID, "variants": rows, "moves": summarise(rows, attacker),
           "measure": "advantage = defender's first jump-out-of-shield frame - the attacker's first shield or jump "
                      "frame (full shield; aerials short-hopped, fast-fallen, L-cancelled)"}
    OUT.mkdir(parents=True, exist_ok=True)
    write_atomic((OUT / f"advantage-{attacker}.json"), json.dumps(out, indent=1))
    return out


def short_hop_airtime(code: str) -> int:
    """Frames a plain short hop stays airborne (hop_v_initial_velocity, gravity, terminal_velocity)."""
    a = json.loads((DATA / "gt" / "fighters" / f"{code}.json").read_text(encoding="utf-8"))["attributes"]
    v, g, vt = a["hop_v_initial_velocity"], a["gravity"], a["terminal_velocity"]
    y, t = 0.0, 0
    while True:
        t += 1
        y += v
        v = max(v - g, -vt)
        if y <= 0:
            return t


def landed_before_input(row: dict, airtime: int | None) -> bool:
    """An aerial variant whose input came after the short hop had landed: the C-stick then does a
    smash (or the A button a jab) on the ground, not the aerial (Fox's AIR_TIMING 24 > his 20)."""
    return airtime is not None and row.get("move") in AERIALS and (row.get("aerial_frame") or 0) >= airtime


def summarise(rows: list[dict], attacker: str | None = None) -> dict:
    """Per move: the best advantage with the defender holding shield through every hit (and how),
    the defender's escape between hits when the stun runs out before the next one, the advantage at
    the farthest spacing that reaches, and the range. With the attacker, aerial variants input
    after its short hop landed are left out (landed_before_input)."""
    out = {}
    by: dict = {}
    airtime = short_hop_airtime(attacker) if attacker else None
    for r in rows:
        if r.get("hit") and r.get("advantage_after_last_hit") is not None and not landed_before_input(r, airtime):
            by.setdefault(r["move"], []).append(r)
    for move, rs in by.items():
        key = lambda r: (r["advantage_after_last_hit"], r["spacing"])
        best = max(rs, key=key)
        far = max(rs, key=lambda r: (r["spacing"], r["advantage_after_last_hit"]))
        gaps = [r for r in rs if r.get("advantage") is not None and r["advantage"] < r["advantage_after_last_hit"]]
        out[move] = {"best": best["advantage_after_last_hit"],
                     "best_how": {k: best.get(k) for k in ("spacing", "aerial_frame", "landing", "hits", "first_hit", "last_hit",
                                                           "attacker_free_by")},
                     "escape_between_hits": best["advantage"] if best in gaps else None,
                     "farthest_spacing": far["spacing"], "at_farthest": far["advantage_after_last_hit"],
                     "range": [min(r["advantage_after_last_hit"] for r in rs), best["advantage_after_last_hit"]],
                     "variants_hitting": len(rs)}
    return out


def resummarise(attacker: str) -> dict:
    """Recompute an existing table's per-move summary (no engine), flag the aerial variants input
    after the short hop landed, and drop their rows from this attacker's punish files."""
    f = OUT / f"advantage-{attacker}.json"
    adv = json.loads(f.read_text(encoding="utf-8"))
    airtime = short_hop_airtime(attacker)
    flagged = 0
    for r in adv["variants"]:
        if landed_before_input(r, airtime):
            r["landed_before_input"] = True
            flagged += 1
    adv["moves"] = summarise(adv["variants"], attacker)
    write_atomic(f, json.dumps(adv, indent=1))
    dropped = 0
    for pf in OUT.glob(f"punish-{attacker}-on-*.json"):
        pdata = json.loads(pf.read_text(encoding="utf-8"))
        keep = {k: e for k, e in pdata["moves"].items() if not landed_before_input(e, airtime)}
        dropped += len(pdata["moves"]) - len(keep)
        if len(keep) != len(pdata["moves"]):
            pdata["moves"] = keep
            write_atomic(pf, json.dumps(pdata, indent=1))
    return {"attacker": attacker, "short_hop_airtime": airtime, "variants_flagged": flagged, "punish_rows_dropped": dropped}


# ---- punishes: the defender's out-of-shield options against each move -------------------------
CAPTURED = {MS[n] for n in MS if n.startswith(("ftCo_MS_CapturePulled", "ftCo_MS_CaptureWait", "ftCo_MS_CaptureDamage"))}
# a punish is a percent rise in a state an opponent's hit or grab puts the attacker in (damage, held or thrown,
# including the command grabs: Falcon / Ganondorf's up-B is CaptureCaptain) or in shield (a hit poking through
# it can leave the attacker shielding, 9% and no flinch: Fox's jc up smash on Puff's GuardOn); a rise in any
# other state is also Pichu's recoil from its own electric moves (before 2026-12-04 every option "punished"
# Pichu's dair, fair and forward smash) or a hit absorbed by Yoshi's double-jump armour
DAMAGED = {MS[n] for n in MS if n.startswith(tuple("ftCo_MS_" + p for p in (
    "Damage", "Capture", "Thrown", "Shouldered", "DownDamage", "YoshiEgg", "KirbyYoshiEgg", "Bury", "ShieldBreak")))} | GUARD


def shield_stun_motion(defender: str) -> int:
    """The motion a defender's shield stun is: GuardSetOff, except Yoshi, whose egg shield has its own
    states (GuardDamage among them, ftYs_Guard)."""
    if defender == "Ys":
        from ..replay.corpus import ids
        return ids("Ys", "GuardDamage")[0]
    return SHIELD_STUN


def _air(pad: dict) -> list[dict]:
    """Jump out of shield (the shield held on the jump press), `pad` on the first airborne frame."""
    return [{"pad": {**SHIELD, "X": True}, "frames": 1}, {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15},
            {"pad": pad, "frames": 1}]


def oos_options(defender: str) -> dict[str, list[dict]]:
    """The defender's out-of-shield options, each the frame its shield stun ends (it faces -x: the
    attacker is at -x)."""
    stun_ms = shield_stun_motion(defender)
    stun = [{"pad": SHIELD, "until": [cond("self", "motion", "eq", stun_ms)], "max": HORIZON},
            {"pad": SHIELD, "until": [cond("self", "motion", "ne", stun_ms)], "max": 60}]
    toward = {"StickX": -1.0}
    landed = {"pad": {}, "until": [cond("self", "motion", "in", sorted(GROUND_ACTIONABLE))], "max": 30}
    # out of GuardOff: GROUND_ACTIONABLE holds Guard / GuardOn / KneeBend, so waiting on it alone ended on the
    # release frame itself and every "drop shield, ..." input fell inside GuardOff and did nothing (found
    # 2026-12-04: Puff's dash attack and dash grab out of a dropped shield never left Wait)
    dropped = {"pad": {}, "until": [cond("self", "motion", "in", sorted(GROUND_ACTIONABLE - {MS["ftCo_MS_Guard"], MS["ftCo_MS_GuardOn"], KNEEBEND}))],
               "max": 30}
    opts = {"shield grab": [{"pad": {**SHIELD, "A": True}, "frames": 1}],
            "jc up smash": [{"pad": {**SHIELD, "X": True}, "frames": 1}, {"pad": {"CStickY": 1.0}, "frames": 1}],
            "jc up-B": [{"pad": {**SHIELD, "X": True}, "frames": 1}, {"pad": {"B": True, **stick(0.0, 1.0)}, "frames": 1}],
            "jump nair": _air({"A": True}), "jump fair": _air({"CStickX": -1.0}), "jump bair": _air({"CStickX": 1.0}),
            "jump uair": _air({"CStickY": 1.0}),
            # moving punishes, for moves that leave the attacker out of reach of the standing options
            "jump nair, drifting in": [{"pad": {**SHIELD, "X": True, **toward}, "frames": 1},
                                       {"pad": toward, "until": [cond("self", "airborne", "eq", 1)], "max": 15},
                                       {"pad": {"A": True, **toward}, "frames": 1}, {"pad": toward, "frames": 25}],
            "jump fair, drifting in": [{"pad": {**SHIELD, "X": True, **toward}, "frames": 1},
                                       {"pad": toward, "until": [cond("self", "airborne", "eq", 1)], "max": 15},
                                       {"pad": {"CStickX": -1.0, **toward}, "frames": 1}, {"pad": toward, "frames": 25}],
            "wavedash in, grab": [{"pad": {**SHIELD, "X": True}, "frames": 1},
                                  {"pad": {}, "until": [cond("self", "airborne", "eq", 1)], "max": 15},
                                  {"pad": {"R": True, "TriggerRight": 1.0, **stick(-0.8, -0.6)}, "frames": 1},
                                  landed, {"pad": {"Z": True}, "frames": 1}],
            # Z on GuardOff's second frame was ignored (no grab out of GuardOff): grab once it ends
            "drop shield, grab": [dropped, {"pad": {"Z": True}, "frames": 1}],
            "drop shield, dash grab": [dropped, {"pad": toward, "frames": 4}, {"pad": {**toward, "Z": True}, "frames": 1}],
            "drop shield, dash attack": [dropped, {"pad": toward, "frames": 4}, {"pad": {**toward, "A": True}, "frames": 1}]}
    if defender in ("Fx", "Fc"):
        opts["jump shine"] = _air({"B": True, **stick(0.0, -1.0)})
    if defender == "Pr":
        # Rest out of shield: down-B cannot interrupt KneeBend (only up-B and up smash can), so it is
        # done on the first airborne frame (aerial Rest has the same frame-1 hitbox) or after the
        # shield is dropped; Pound (side-B) the same two ways, toward the attacker
        down_b, side_b = {"B": True, **stick(0.0, -1.0)}, {"B": True, **stick(-1.0, 0.0)}
        opts["jump rest"] = _air(down_b)
        opts["drop shield, rest"] = [dropped, {"pad": down_b, "frames": 1}]
        opts["jump pound"] = _air(side_b)
        opts["drop shield, pound"] = [dropped, {"pad": side_b, "frames": 1}]
    return {k: stun + v + [{"pad": {}, "frames": HORIZON}] for k, v in opts.items()}


DEFENCES = {"shield": lambda aerial: after_move(aerial)["shield"],
            "jump": lambda aerial: after_move(aerial)["jump a"],
            "jump, other parity": lambda aerial: after_move(aerial)["jump b"]}


def punish(attacker: str, defender: str, workers: int = 6, progress=print, retries: int = 8) -> dict:
    """Each move's best variant and its farthest-spacing one (from the advantage table) against each of
    the defender's out-of-shield options, the attacker shielding or jumping the first frame it can. A
    punish: the defender hits or grabs the attacker before the attacker hits it again; a move is
    punished by an option when no defence avoids it.

    The advantage table is measured on Fox's shield, so a variant can miss a smaller or lower shield
    (Puff's): one that puts no shield stun on this defender is listed under misses_shield, not judged
    (before 2026-12-04 it was, against an idle attacker, so every late option "punished" it), and the
    move's next closer hitting variant from the table is tried in its place, up to `retries` times."""
    t0 = time.time()
    adv = json.loads((OUT / f"advantage-{attacker}.json").read_text(encoding="utf-8"))
    pick = []
    for move, m in adv["moves"].items():
        for how in ({"spacing": m["best_how"]["spacing"], "aerial_frame": m["best_how"].get("aerial_frame")},
                    {"spacing": m["farthest_spacing"], "aerial_frame": None}):
            r = next((v for v in adv["variants"] if v["move"] == move and v.get("hit") and v["spacing"] == how["spacing"]
                      and (how["aerial_frame"] is None or v.get("aerial_frame") == how["aerial_frame"])), None)
            if r and (move, r["spacing"], r.get("aerial_frame")) not in {(p[0], p[1], p[2]) for p in pick}:
                pick.append((move, r["spacing"], r.get("aerial_frame"), r.get("advantage_after_last_hit")))
    airtime = short_hop_airtime(attacker)
    oos = oos_options(defender)
    stun_ms = shield_stun_motion(defender)
    out: dict = {}
    missed: dict = {}
    tried = {(p[0], p[1], p[2]) for p in pick}
    with EnginePool(_scenario(attacker, defender, pick[0][1], -1 if pick[0][0] == "bair" else 1), workers) as pool:
        ops = trace_ops(pool.engines[0], [0, 1])
        for _round in range(retries + 1):
            reached: set = set()
            for facing, d in sorted({(-1 if m == "bair" else 1, sp) for m, sp, _k, _a in pick}):
                root = f"f{facing}d{d:g}"
                pool.add_scenario_root(root, _scenario(attacker, defender, d, facing))
                br = []
                for move, sp, k, a in pick:
                    if sp != d or (-1 if move == "bair" else 1) != facing:
                        continue
                    aerial = move in AERIALS
                    steps = aerial_steps(move, k) if aerial else (GROUND.get(move) or SPECIALS.get(attacker, {}).get(move))
                    for dn, dsteps in DEFENCES.items():
                        for on, osteps in oos.items():
                            br.append(((move, sp, k, a, dn, on), {0: Program(dn, "attack", {}, steps=steps + dsteps(aerial)),
                                                                  1: Program(on, "oos", {}, steps=osteps)}))
                for (move, sp, k, a, dn, on), tr in pool.run(br, HORIZON + 40, ops, root=root):
                    at, de = split(tr, 2)
                    p_a, p_d = at[0]["percent"], de[0]["percent"]
                    hits = [x["j"] for x in de if x["motion"] == stun_ms]
                    key = f"{move} @ {sp:g}" + (f", aerial on {k}" if k is not None else "")
                    if not hits:
                        missed.setdefault(key, {"move": move, "spacing": sp, "aerial_frame": k})
                        continue
                    reached.add(key)
                    after = hits[-1]
                    got = next((x["j"] for x in at if x["j"] > after and ((x["percent"] > p_a + 0.01 and x["motion"] in DAMAGED) or x["motion"] in CAPTURED)), None)
                    again = next((x["j"] for x in de if x["j"] > after and x["percent"] > p_d + 0.01), None)
                    e = out.setdefault(key, {"move": move, "spacing": sp, "aerial_frame": k, "advantage_after_last_hit": a, "oos": {}})
                    e["oos"].setdefault(on, {})[dn] = bool(got is not None and (again is None or got < again))
                    if e["oos"][on][dn]:
                        # frames from the last shield hit to the punish connecting: the attacker only holds shield or
                        # mashes jump, so a slow option (a dropped shield is 15 frames of GuardOff) can catch it
                        # later than a real opponent would wait; read punished_by with this beside it
                        e.setdefault("connects_after_hit", {}).setdefault(on, {})[dn] = got - after
                pool.drop_root(root)
            # a variant that missed in every run is out; its move gets the next closer hitting variant
            # (same aerial timing first), unless another variant of the move already reached this shield
            for key in reached:
                missed.pop(key, None)
            have = {e["move"] for e in out.values()}
            nxt = []
            for key, mv in missed.items():
                if (mv["move"], mv["spacing"], mv["aerial_frame"]) not in {(p[0], p[1], p[2]) for p in pick} or mv["move"] in have:
                    continue
                cands = [v for v in adv["variants"] if v["move"] == mv["move"] and v.get("hit") and v["spacing"] < mv["spacing"]
                         and v.get("advantage_after_last_hit") is not None and not landed_before_input(v, airtime)
                         and (v["move"], v["spacing"], v.get("aerial_frame")) not in tried]
                cands.sort(key=lambda v: (v.get("aerial_frame") == mv["aerial_frame"], v["spacing"], v["advantage_after_last_hit"]),
                           reverse=True)
                # at least 2 units closer when the table has it (refined variants sit 0.5 apart)
                cands = [v for v in cands if v["spacing"] <= mv["spacing"] - 2.0] or cands
                if cands and all(n[0] != mv["move"] for n in nxt):
                    v = cands[0]
                    nxt.append((v["move"], v["spacing"], v.get("aerial_frame"), v["advantage_after_last_hit"]))
                    tried.add((v["move"], v["spacing"], v.get("aerial_frame")))
            if not nxt:
                break
            pick = nxt
    for e in out.values():
        e["punished_by"] = sorted(on for on, r in e["oos"].items() if all(r.values()))
    res = {"attacker": attacker, "defender": defender, "seconds": round(time.time() - t0, 1), "moves": out,
           "misses_shield": sorted(missed), "never_reached": sorted({m["move"] for m in missed.values()} - {e["move"] for e in out.values()}),
           "measure": "punished by: the out-of-shield options that hit or grab the attacker whether it shields or jumps "
                      "the first frame it can (variants that put no shield stun on this defender: misses_shield)"}
    write_atomic((OUT / f"punish-{attacker}-on-{defender}.json"), json.dumps(res, indent=1))
    progress(f"  {attacker} on {defender}: {len(out)} variants, {len(missed)} missing the shield, {res['seconds']}s")
    return res


# ---- staleness: the same hits with the move already in the attacker's stale queue -------------
# pl/player.h: StaticPlayer.stale_moves at +0xBC is a StaleMoveTable: current_index (s32), then
# StaleMoves[10] of (u16 move_id, u16 attack_instance). ft_80089118 walks the 9 newest entries and
# takes Fighter_804D6548[i] (PlCo.dat) off the multiplier for each one that is this move; the
# hitbox's damage is staled when the hitbox is set (ftColl_8007ABD0), and a shield hit reads it
# truncated (ftColl_80076CBC, getEnvDmg). Only hits on a body enter the queue (ftColl_8007891C);
# hits on a shield never do.
STALE_TABLE = 0xBC
ATTACK_ID = {"jab": 2, "dash attack": 6, "forward tilt": 7, "up tilt": 8, "down tilt": 9, "forward smash": 10,
             "up smash": 11, "down smash": 12, "nair": 13, "fair": 14, "bair": 15, "uair": 16, "dair": 17,
             "shine": 21}


def stale_values(eng) -> list[float]:
    """The per-position staling amounts (newest first) the game uses, read from the engine."""
    from ..engine import layout as L
    ptr = eng.mem([("u32", L.symbols()["Fighter_804D6548"].address)])[0]
    return [round(v, 4) for v in eng.mem([("f32", ptr + 4 * i) for i in range(10)])]


def _stale_root(pool, base: str, name: str, slot: int, move_id: int, n: int) -> None:
    """From root `base`, the attacker's stale queue holding `move_id` in its n newest entries (and
    nothing else), kept as root `name` on every engine."""
    import threading
    from ..engine import layout as L
    table = L.player_slot(slot) + STALE_TABLE
    writes = [("s32", table, n)]
    for i in range(10):
        writes += [("u16", table + 4 + 4 * i, move_id if i < n else 0), ("u16", table + 6 + 4 * i, 60000 + i if i < n else 0)]

    errs: list = []

    def one(eng):
        try:
            eng.load(base)
            eng.mem(writes=writes)
            eng.save(name)
        except BaseException as e:  # noqa: BLE001 - raised below: else an older root of this name ran on, unstaled
            errs.append(e)
    ths = [threading.Thread(target=one, args=(e,)) for e in pool.engines]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    if errs:
        raise errs[0]


def _hitlag_and_stun(rr: dict) -> tuple[int | None, int | None]:
    """From the run where both hold shield: the defender's frames of shield stun after the last hit,
    split into those spent frozen in hitlag and the stun proper."""
    d = rr[("shield", "hold")][1]
    hits = [x["j"] for i, x in enumerate(d) if x["motion"] == SHIELD_STUN and (i == 0 or d[i - 1]["motion"] != SHIELD_STUN)]
    if not hits:
        return None, None
    after = [x for x in d if x["j"] >= hits[-1]]
    end = next((i for i, x in enumerate(after) if x["motion"] != SHIELD_STUN), len(after))
    # frozen frames hold GuardSetOff's animation at its start (-1 on the hit frame, where the
    # hitlag counter still reads 0, then 0); the stun proper is the frames it advances. Fox's
    # fresh shine: frozen on 1-4, stun on 5-8, free on 9 (0.45 x 5 + 2 = 4.25 -> 4)
    stun = sum(1 for x in after[:end] if x["frame"] > 0)
    return end - stun, stun


def stale(attacker: str, defender: str = "Fx", workers: int = 6, levels=(0, 1, 2, 3), progress=print) -> dict:
    """Each move's best variant (from the advantage table) with the move in the attacker's stale
    queue 0-3 times (its newest entries): the defender's hitlag and shield stun after the last hit
    and the advantage after the last hit. The move's attack id is checked against the engine."""
    from ..engine import layout as L
    t0 = time.time()
    adv = json.loads((OUT / f"advantage-{attacker}.json").read_text(encoding="utf-8"))
    pick = []
    for move, m in adv["moves"].items():
        if move not in ATTACK_ID:
            continue
        how = m["best_how"]
        r = next((v for v in adv["variants"] if v["move"] == move and v.get("hit") and v["spacing"] == how["spacing"]
                  and v.get("aerial_frame") == how.get("aerial_frame")), None)
        if r:
            pick.append((move, r["spacing"], r.get("aerial_frame")))
    out: dict = {}
    with EnginePool(_scenario(attacker, defender, pick[0][1], -1 if pick[0][0] == "bair" else 1), workers) as pool:
        ops = trace_ops(pool.engines[0], [0, 1])
        ops_id = ops + [("s32", pool.engines[0].fighter_ptrs()[0] + L.fighter_offset("x2068_attackID"))]
        values = stale_values(pool.engines[0])
        for move, sp, k in pick:
            facing = -1 if move == "bair" else 1
            base = f"f{facing}d{sp:g}"
            pool.add_scenario_root(base, _scenario(attacker, defender, sp, facing))
            aerial = move in AERIALS
            steps = aerial_steps(move, k) if aerial else (GROUND.get(move) or SPECIALS.get(attacker, {}).get(move))
            v = ({"move": move, "spacing": sp, "aerial_frame": k, "aerial": aerial}, steps, facing)
            probe = pool.run([("id", {0: Program("a", "attack", {}, steps=steps + after_move(aerial)["shield"]),
                                      1: Program("hold", "defend", {}, steps=defender_programs()["hold"])})],
                             HORIZON, ops_id, root=base)[0][1]
            ids = sorted({r[-1] for r in probe if r[-1] > 1})
            e = out.setdefault(move, {"spacing": sp, "aerial_frame": k, "attack_id": ATTACK_ID[move],
                                      "attack_ids_seen": ids, "by_stale": {}})
            for n in levels:
                root = f"{base}s{n}"
                _stale_root(pool, base, root, 0, ATTACK_ID[move], n)
                runs = _play(pool, ops, [(0, v)], root)
                pool.drop_root(root)
                if 0 not in runs or len(runs[0]) < len(PAIRS):
                    e["by_stale"][str(n)] = {"hit": False}
                    continue
                meas = _measure(runs[0])
                hitlag, stun = _hitlag_and_stun(runs[0])
                e["by_stale"][str(n)] = {"multiplier": round(1.0 - sum(values[:n]), 4), "hitlag": hitlag, "shield_stun": stun,
                                         "advantage_after_last_hit": meas.get("advantage_after_last_hit")}
            pool.drop_root(base)
            progress(f"  {attacker} {move}: " + "; ".join(
                f"x{n} stun {r.get('shield_stun')} adv {r.get('advantage_after_last_hit')}"
                for n, r in e["by_stale"].items()) + ("" if ATTACK_ID[move] in ids else f"  (attack id {ids}!)"))
    res = {"attacker": attacker, "defender": defender, "stale_values": values, "seconds": round(time.time() - t0, 1),
           "moves": out,
           "measure": "the move in the attacker's stale queue n times (its n newest entries); hitlag and shield_stun: the "
                      "defender's frames frozen and then stunned after the last hit; advantage as in advantage-<code>.json"}
    write_atomic((OUT / f"stale-{attacker}.json"), json.dumps(res, indent=1))
    return res


# ---- the defender's shield: full press, light press, powershield ----------------------------
# ftCo_Guard.c ftCo_80092F2C: stun = x28C * (damage * (1 - (lightshield * (x2E8 - x2E4) + x2E4))) + x290,
# so a light press (lightshield below 1) stuns longer: up to 1.5 * damage * 0.95 + 2 at the lightest.
# The shield's pushback is guard_vel = stun * x294, times x2BC (0.6) unless the hit was powershielded.
# A powershield (ftCo_80093A50, GuardReflect: a digital press within powershield_input_window of the
# trigger moving) leaves the stun formula alone; for x2B4 (3) frames a physical hit takes no shield
# damage and is not pushed back at the 0.6 rate (ftColl_80076CBC, x221C_b2).
# analog only, the lightest press that still shields: Felk's trigger reaches the game at about x1.82
# (raw/140), so 0.18 reads 0.33 against analog_shoulder_deadzone 0.30: lightshield (0.33 - 0.3) / 0.7
LIGHT = {"TriggerRight": 0.18}
MODE_LEAD = 4                             # idle frames before the attacker starts, in shield_modes


def _mode_defender(mode: str, press_at: int | None) -> dict[str, list[dict]]:
    """The defender's three programs (hold / jump a / jump b) for a shield mode. full and light start
    shielding (the scenario's shield); powershield starts standing and presses digital R at press_at."""
    if mode == "powershield":
        pre = ([{"pad": {}, "frames": press_at}] if press_at else []) + [{"pad": {"R": True}, "frames": 1}]
        held = {"R": True}
    else:
        pre = []
        held = SHIELD if mode == "full" else LIGHT
    stun = [{"pad": held, "until": [cond("self", "motion", "eq", SHIELD_STUN)], "max": HORIZON}]
    jump = {**held, "X": True}
    return {"hold": pre + [{"pad": held, "frames": HORIZON}],
            "jump a": pre + stun + [{"pads": [jump, held], "frames": HORIZON}],
            "jump b": pre + stun + [{"pads": [held, jump], "frames": HORIZON}]}


def _scenario_mode(attacker: str, defender: str, d: float, facing: int, standing: bool) -> dict:
    sc = _scenario(attacker, defender, d, facing)
    if standing:
        sc["players"][1]["state"] = {"preset": "standing"}
        sc = scn.normalize(sc)
    return sc


def shield_modes(attacker: str, defender: str = "Fx", workers: int = 6, progress=print,
                 moves: list[str] | None = None, modes: tuple[str, ...] = ("full", "light", "powershield")) -> dict:
    """Each move's best variant (from the advantage table) against a full shield, a light shield and
    a powershield: advantage after the last hit, the defender's hitlag and stun, the distance between
    the two when the defender can first act, and the shield health the hit took. moves / modes
    re-measure only those, merged into the existing modes-<attacker>.json."""
    from ..engine import layout as L
    t0 = time.time()
    adv = json.loads((OUT / f"advantage-{attacker}.json").read_text(encoding="utf-8"))
    pick = []
    for move, m in adv["moves"].items():
        how = m["best_how"]
        r = next((v for v in adv["variants"] if v["move"] == move and v.get("hit") and v["spacing"] == how["spacing"]
                  and v.get("aerial_frame") == how.get("aerial_frame")), None)
        if r and r.get("first_hit") is not None and (not moves or move in moves):
            pick.append((move, r["spacing"], r.get("aerial_frame"), r["first_hit"]))
    prev = OUT / f"modes-{attacker}.json"
    out: dict = (json.loads(prev.read_text(encoding="utf-8")).get("moves") or {}) if moves and prev.exists() else {}
    with EnginePool(_scenario(attacker, defender, pick[0][1], -1 if pick[0][0] == "bair" else 1), workers) as pool:
        ops = trace_ops(pool.engines[0], [0, 1])
        fp1 = pool.engines[0].fighter_ptrs()[1]
        extra = [("f32", fp1 + L.fighter_offset("shield_health")), ("f32", fp1 + L.fighter_offset("lightshield_amount"))]
        for move, sp, k, first_hit in pick:
            facing = -1 if move == "bair" else 1
            aerial = move in AERIALS
            # a few idle frames first, so a light press has been read (the shield's lightshield value
            # updates while held) and a powershield press can come before a frame-1 hitbox (shine)
            steps = [{"pad": {}, "frames": MODE_LEAD}] + (aerial_steps(move, k) if aerial else
                                                          (GROUND.get(move) or SPECIALS.get(attacker, {}).get(move)))
            first_hit += MODE_LEAD
            e = out.setdefault(move, {"spacing": sp, "aerial_frame": k, "modes": {}})
            for mode in modes:
                root = f"m{mode}f{facing}d{sp:g}"
                pool.add_scenario_root(root, _scenario_mode(attacker, defender, sp, facing, mode == "powershield"))
                # a standing defender meets the move at another frame than a shielding one: try the
                # press 1-4 frames before the expected hit, then on and after it (in case a shield raised
                # late is met later), and keep the first whose hit was powershielded:
                # it took no shield damage (the GuardReflect state outlasts the reflect window,
                # x221C_b2 for PlCo x2B4 = 3 frames, so being in the state is not enough)
                offsets = (2, 1, 3, 4, 0, -1, -2, -3, -4, -5, -6) if mode == "powershield" else (None,)
                chosen = None
                for off in offsets:
                    defs = _mode_defender(mode, max(0, first_hit - off) if off is not None else None)
                    br = []
                    for an, dn in PAIRS:
                        br.append(((an, dn), {0: Program(an, "attack", {}, steps=steps + after_move(aerial)[an]),
                                              1: Program(dn, "defend", {}, steps=defs[dn])}))
                    rows = dict(pool.run(br, HORIZON, ops + extra, root=root))
                    rr = {key: split(tr, 2) for key, tr in rows.items()}
                    meas = _measure(rr)
                    if not meas.get("hit"):
                        continue
                    d0 = rr[("shield", "hold")][1]
                    h0 = next(x["j"] for x in d0 if x["motion"] == SHIELD_STUN)
                    hp0 = {r[0]: r[-2] for r in rows[("shield", "hold")]}
                    took = (hp0[h0 - 1] - hp0[h0 + 1]) if h0 - 1 in hp0 and h0 + 1 in hp0 else None
                    if off is None or (took is not None and took < 0.5):
                        chosen = (rows, rr, meas, off)
                        break
                pool.drop_root(root)
                if chosen is None:
                    e["modes"][mode] = {"hit": False}
                    continue
                rows, rr, meas, off = chosen
                hitlag, stun = _hitlag_and_stun(rr)
                raw = rows[("shield", "hold")]
                a_rows, d_rows = rr[("shield", "hold")]
                hits = [x["j"] for i, x in enumerate(d_rows) if x["motion"] == SHIELD_STUN and (i == 0 or d_rows[i - 1]["motion"] != SHIELD_STUN)]
                free = next((x["j"] for x in d_rows if x["j"] > hits[-1] and x["motion"] != SHIELD_STUN), None)
                at = {x["j"]: x for x in a_rows}
                dt = {x["j"]: x for x in d_rows}
                gap = round(abs(dt[free]["x"] - at[free]["x"]), 2) if free in dt and free in at else None
                hp_at = {r[0]: r[-2] for r in raw}
                hp = [hp_at.get(hits[0] - 1), hp_at.get(hits[0] + 1)]
                ls = [r[-1] for r in raw if r[0] >= hits[0]][:1]
                powered = any(x["motion"] == MS["ftCo_MS_GuardReflect"] for x in d_rows if x["j"] < hits[0] + 1)
                e["modes"][mode] = {"advantage_after_last_hit": meas.get("advantage_after_last_hit"),
                                    "hitlag": hitlag, "shield_stun": stun, "distance_when_free": gap,
                                    # the health the hit took (two frames of the held shield's shrinking included)
                                    "shield_damage": round(hp[0] - hp[1], 2) if None not in hp else None,
                                    "lightshield": round(ls[0], 3) if ls else None,
                                    "reflect_state_at_hit": powered, "press_before_hit": off}
            progress(f"  {attacker} {move}: " + "; ".join(
                f"{m} {r.get('advantage_after_last_hit')} (stun {r.get('shield_stun')}, gap {r.get('distance_when_free')})"
                for m, r in e["modes"].items()))
    res = {"attacker": attacker, "defender": defender, "seconds": round(time.time() - t0, 1), "moves": out,
           "measure": "full: R and the trigger fully pressed; light: the trigger alone at Felk 0.18 (in-game 0.33, "
                      "lightshield 0.041: nearly the lightest shield); powershield: standing, digital R pressed from 4 "
                      "frames before the expected hit to 6 after it, the first press whose hit took no shield damage "
                      "kept (press_before_hit; hit false: none did). distance_when_free: between the fighters on the defender's first frame "
                      "out of shield stun. advantage_after_last_hit: the attacker's, negative = minus"}
    write_atomic((OUT / f"modes-{attacker}.json"), json.dumps(res, indent=1))
    return res


TOP = ["Fx", "Fc", "Ms", "Ca", "Pe", "Pr", "Sk"]


def matrix(attackers: list[str], defenders: list[str], workers: int = 4, wait: bool = True, progress=print) -> dict:
    """The punish stage for every attacker x defender pair, each attacker as soon as its advantage table
    (with the current grid) exists: with wait, it polls for tables a running `cast` is still writing."""
    done: dict = {}
    pending = list(attackers)
    while pending:
        ready = []
        for a in pending:
            f = OUT / f"advantage-{a}.json"
            try:
                ok = json.loads(f.read_text(encoding="utf-8")).get("grid") == json.loads(json.dumps(GRID))
            except (OSError, ValueError):
                ok = False
            if ok:
                ready.append(a)
        if not ready:
            if not wait:
                break
            time.sleep(60)
            continue
        for a in ready:
            pending.remove(a)
            for d in defenders:
                if (OUT / f"punish-{a}-on-{d}.json").exists() and \
                        (OUT / f"punish-{a}-on-{d}.json").stat().st_mtime > (OUT / f"advantage-{a}.json").stat().st_mtime:
                    continue
                res = punish(a, d, workers, progress)
                done[(a, d)] = {k: e["punished_by"] for k, e in res["moves"].items()}
    return done


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ssbm.analysis.shield_safety")
    ap.add_argument("what", choices=("advantage", "cast", "punish", "matrix", "stale", "modes", "resummarise"))
    ap.add_argument("--attackers", default=",".join(TOP))
    ap.add_argument("--defenders", default=",".join(TOP))
    ap.add_argument("--no-wait", action="store_true", help="matrix: only the attackers whose tables exist now")
    ap.add_argument("--attacker", default="Fx")
    ap.add_argument("--defender", default="Fx")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args(argv)
    if args.what == "resummarise":
        for a in (CAST if args.attacker == "all" else [args.attacker]):
            print(resummarise(a))
        return 0
    if args.what == "modes":
        for a in (CAST if args.attacker == "all" else [args.attacker]):
            shield_modes(a, args.defender, args.workers)
        return 0
    if args.what == "stale":
        if args.attacker != "all":
            stale(args.attacker, args.defender, args.workers)
            return 0
        # every character in turn, each once its advantage table (current grid) exists
        pending = list(CAST)
        while pending:
            for a in list(pending):
                f = OUT / f"advantage-{a}.json"
                try:
                    ready = json.loads(f.read_text(encoding="utf-8")).get("grid") == json.loads(json.dumps(GRID))
                except (OSError, ValueError):
                    ready = False
                if not ready:
                    continue
                pending.remove(a)
                g = OUT / f"stale-{a}.json"
                if g.exists() and g.stat().st_mtime > f.stat().st_mtime:
                    continue
                stale(a, args.defender, args.workers)
            if pending:
                if args.no_wait:
                    break
                time.sleep(60)
        return 0
    if args.what == "matrix":
        matrix(args.attackers.split(","), args.defenders.split(","), args.workers, wait=not args.no_wait)
        return 0
    if args.what == "punish":
        res = punish(args.attacker, args.defender, args.workers)
        for key, e in sorted(res["moves"].items(), key=lambda kv: -(kv[1]["advantage_after_last_hit"] or -99)):
            a = e["advantage_after_last_hit"]
            head = f"  {key:28s} ({a:+d}): " if a is not None else f"  {key:28s} (?): "
            print(head + (("punished by " + ", ".join(e["punished_by"])) if e["punished_by"] else "safe"), flush=True)
        return 0
    who = CAST if args.what == "cast" else [args.attacker]
    for a in who:
        f = OUT / f"advantage-{a}.json"
        if args.what == "cast" and f.exists() and json.loads(f.read_text(encoding="utf-8")).get("grid") == json.loads(json.dumps(GRID)):
            print(f"{a}: done with this grid, skipped")
            continue
        res = advantage(a, args.defender, args.workers)
        print(f"{a} on {args.defender}'s shield ({res['seconds']}s):")
        for move, m in sorted(res["moves"].items(), key=lambda kv: -kv[1]["best"]):
            how = m["best_how"]
            print(f"  {move:14s} best {m['best']:+3d} (spacing {how['spacing']:g}"
                  + (f", aerial on frame {how['aerial_frame']}" if how.get("aerial_frame") is not None else "")
                  + (f", {how['landing']}" if how.get("landing") else "")
                  + (f", free by {how['attacker_free_by']}" if how.get("attacker_free_by") == "jump" else "") + ")"
                  + (f"; the defender can jump out between its hits: {m['escape_between_hits']:+d}" if m["escape_between_hits"] is not None else "")
                  + f"; at its farthest spacing {m['farthest_spacing']:g}: {m['at_farthest']:+d}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
