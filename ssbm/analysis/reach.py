"""Reach prefilter for the follow-up search: skip follow-ups whose hitboxes cannot come near the victim.

At a node the victim, doing nothing, follows the same path whatever the attacker tries until it is hit. One engine
run per node (the attacker standing once actionable, the victim doing nothing) records that path: the victim's hurt
capsules on every frame (Fighter.hurt_capsules, fp+0x11A0, HurtCapsule a_pos/b_pos/scale) and the frame the attacker
can act (the follow-ups' `ready` step). Each follow-up's hitboxes are measured once per attacker from a standing Wait
on Final Destination (HitCapsule x58 -> x4C swept centre and scale, fp+0x914, four slots; grabs are among them), both
with the stick toward the facing direction and away, as offsets from where it started. A follow-up's gap at a node is
the closest approach of its hitboxes, placed at the attacker's position and facing when it can act, to the victim's
hurt capsules on the same frame (+-1), minus both radii. combo.run(prefilter=margin) runs only the follow-ups with a
gap within the margin; the engine still decides every hit. Airborne nodes (combo.run(prefilter_air=True)): see
air_envelope / air_gaps below. A node whose victim comes near the camera bounds is never filtered (CAMERA_MARGIN).

Ground truth (2026-10-10, Falcon, 300 throw nodes regenerated exactly and compared with the stored combo trees, plus
complete first passes on sample nodes): no follow-up that hit had a gap above 0.63 units; airborne nodes (432 nodes of
the twelve two-deep Falcon stomp trees regenerated exactly, 32 with complete first passes): 1.43 units.
"""
from __future__ import annotations

import hashlib
import json
import math

from ..config import DATA
from ..engine import layout as L

ENV_DIR = DATA / "analysis" / "combo" / "envelopes"
HB_OFF, HB_SIZE, HURT_OFF, HURT_SIZE, HURT_LEN = 0x914, 0x138, 0x11A0, 0x4C, 0x119E
# A victim off camera takes 1% now and then (the magnifying-glass damage), and how the camera frames it depends on where
# the attacker is: a follow-up that never touches it can then "hit" for 1% (seen 2026-10-10: Ca stomp trees at 60-75%,
# double-jump aerials keeping Falcon airborne until the victim, near the side blast zone, took 1%). A node whose victim
# path comes within this many units of the stage's camera bounds (data/gt/stages, derived.camera_bounds) is not
# filtered.
CAMERA_MARGIN = 10.0
RUN = float("-inf")                               # a gap that means undecided: the follow-up is run


def camera_bounds(stage: str) -> tuple[float, float, float, float]:
    """(left, right, bottom, top) of the stage's camera, shrunk by CAMERA_MARGIN."""
    b = json.loads((DATA / "gt" / "stages" / f"{stage.removesuffix('.dat')}.json").read_text(encoding="utf-8"))["derived"]["camera_bounds"]
    m = CAMERA_MARGIN
    return b["left"] + m, b["right"] - m, b["bottom"] + m, b["top"] - m


def near_edge(hurt: dict, cam) -> bool:
    """True when any of the victim's hurt capsules ({frame: [(a, b, r), ...]}) leaves the shrunk camera bounds."""
    left, right, bottom, top = cam
    return any(not (left <= x <= right and bottom <= y <= top) for caps in hurt.values() for qa, qb, _r in caps for x, y in (qa, qb))


def _key(follow_ups) -> str:
    """Identifies the follow-up programs an envelope was measured for."""
    return hashlib.sha1(json.dumps([follow_ups(1.0, True), follow_ups(-1.0, True)], sort_keys=True).encode()).hexdigest()[:12]


def envelope(character: str, follow_ups, workers: int = 8) -> dict:
    """{"<name>|<rel>": [[frame, [[px, py, cx, cy, r], ...]], ...]} for every grounded follow-up of `character`
    (rel +1: stick toward the facing direction, -1: away), measured once and cached under data/."""
    from .. import scenario as scn
    from ..engine.pool import EnginePool, Program
    from ..engine.setups import grab_scenario
    key = _key(follow_ups)
    path = ENV_DIR / f"{character}-{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["programs"]

    def setup(ax: float) -> dict:
        sc = grab_scenario(character, "Fx", "GrNLa.dat", 0.0)
        sc["players"][0]["x"] = ax
        sc["players"][0]["state"] = {"preset": "standing", "action_state": "ftCo_MS_Wait", "frame": 0}
        sc["players"][1]["x"] = 80.0                   # far in front: never reached (checked below)
        return scn.normalize(sc)
    from ..engine.followups import ALWAYS_RUN, HORIZON
    out = {}
    with EnginePool(setup(-50.0), workers) as pool:
        pool.add_scenario_root("away", setup(45.0))
        eng = pool.engines[0]
        fp, vp = pool.fps[id(eng)][0], pool.fps[id(eng)][1]
        ops = [("f32", fp + L.fighter_offset("cur_pos")), ("f32", vp + L.fighter_offset("x1830_percent"))]
        for i in range(4):
            h = fp + HB_OFF + i * HB_SIZE
            ops += [("u32", h), ("f32", h + 0x58), ("f32", h + 0x5C), ("f32", h + 0x4C), ("f32", h + 0x50), ("f32", h + 0x1C)]
        nothing = Program("nothing", "escape", {}, steps=[{"pad": {}, "frames": 1}])
        for rel, root, x0 in ((1.0, "root", -50.0), (-1.0, "away", 45.0)):
            rows = pool.run([(n, {0: Program(n, "reach", {}, steps=st), 1: nothing}) for n, st in follow_ups(rel, True)
                             if not n.startswith(ALWAYS_RUN)],   # projectiles, edge moves: never prefiltered
                            HORIZON, ops, root=root)
            for n, tr in rows:
                if tr[-1][2] != tr[0][2]:
                    raise RuntimeError(f"reach envelope: {character} {n} hit the far victim")
                frames = []
                for row in tr:
                    hbs = [[row[4 + 6 * i] - x0, row[5 + 6 * i], row[6 + 6 * i] - x0, row[7 + 6 * i], row[8 + 6 * i]]
                           for i in range(4) if row[3 + 6 * i]]
                    if hbs:
                        frames.append([row[0], hbs])
                out[f"{n}|{int(rel)}"] = frames
    ENV_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"character": character, "key": key, "programs": out}), encoding="utf-8")
    return out


def path_ops(fps: list, a: int, v: int) -> list:
    """Trace ops for the node path run: the attacker's position and facing, the victim's hurt capsules."""
    fa, fv = fps[a], fps[v]
    pos = fa + L.fighter_offset("cur_pos")
    ops = [("f32", pos), ("f32", pos + 4), ("f32", fa + L.fighter_offset("facing_dir")), ("u8", fv + HURT_LEN)]
    for i in range(15):
        h = fv + HURT_OFF + i * HURT_SIZE
        ops += [("f32", h + 0x28), ("f32", h + 0x2C), ("f32", h + 0x34), ("f32", h + 0x38), ("f32", h + 0x1C)]
    return ops


def seg_dist(p1, p2, q1, q2) -> float:
    """Distance between 2D segments p1p2 and q1q2."""
    def clamp(x):
        return max(0.0, min(1.0, x))
    d1 = (p2[0] - p1[0], p2[1] - p1[1])
    d2 = (q2[0] - q1[0], q2[1] - q1[1])
    r = (p1[0] - q1[0], p1[1] - q1[1])
    a, e, f = d1[0] ** 2 + d1[1] ** 2, d2[0] ** 2 + d2[1] ** 2, d2[0] * r[0] + d2[1] * r[1]
    if a < 1e-9 and e < 1e-9:
        return math.hypot(*r)
    if a < 1e-9:
        s, t = 0.0, clamp(f / e)
    else:
        c = d1[0] * r[0] + d1[1] * r[1]
        if e < 1e-9:
            t, s = 0.0, clamp(-c / a)
        else:
            b = d1[0] * d2[0] + d1[1] * d2[1]
            den = a * e - b * b
            s = clamp((b * f - c * e) / den) if den > 1e-9 else 0.0
            t = (b * s + f) / e
            if t < 0:
                t, s = 0.0, clamp(-c / a)
            elif t > 1:
                t, s = 1.0, clamp((b - c) / a)
    return math.hypot(p1[0] + d1[0] * s - q1[0] - d2[0] * t, p1[1] + d1[1] * s - q1[1] - d2[1] * t)


def gaps(env: dict, rows: list, t_ready: int, names: list[tuple[str, float]], horizon: int, slack: int = 1,
         cam=None, cap: float | None = None) -> dict:
    """{name: gap} for (follow-up name, stick sign) pairs at a node, from its path run rows (path_ops) and the frame
    the attacker can act; None when the follow-up has no hitbox within the horizon; RUN for all when the victim comes
    near the camera bounds `cam` (camera_bounds)."""
    hurt, att = {}, {}
    for row in rows:
        att[row[0]] = row[1:4]
        hurt[row[0]] = [((row[5 + 5 * i], row[6 + 5 * i]), (row[7 + 5 * i], row[8 + 5 * i]), row[9 + 5 * i])
                        for i in range(row[4])]
    if cam is not None and near_edge(hurt, cam):
        return {n: RUN for n, _ in names}
    x0, y0, face = att[t_ready]
    samples = []
    for name, stick in names:
        for j, hbs in env[f"{name.removeprefix('back: ')}|{int(round(stick * face))}"]:
            t = t_ready + j
            if t > horizon:
                break
            for px, py, cx, cy, r in hbs:
                samples.append((name, t, x0 + face * px, y0 + py, x0 + face * cx, y0 + cy, r))
    got = min_gaps(samples, hurt, slack, cap)
    return {name: got.get(name) for name, _ in names}


def min_gaps(samples: list, hurt: dict, slack: int, cap: float | None = None) -> dict:
    """With cap: for callers that only ask "gap <= cap?" (the follow-up search's prefilter and planner). Per frame one box
    around all the victim's capsules, widened by the largest radius; a sample whose segment's box is farther than cap
    from it on every frame it is compared with (less its own radius) is not computed: its lower bound stands in, which
    is above cap. So every key's "<= cap" answer and its presence (absent: no capsule on its frames) are exactly
    min_gaps_full's; a value above cap may be a lower bound instead of the exact gap. Without cap: min_gaps_exact."""
    if cap is None:
        return min_gaps_exact(samples, hurt, slack)
    import os
    if os.environ.get("SSBM_GAPS_FULL") == "1":
        return min_gaps_full(samples, hurt, slack)
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0, nf = frames[0], frames[-1] - frames[0] + 1
    caps = np.full((nf, 15, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    with np.errstate(invalid="ignore"), __import__("warnings").catch_warnings():
        __import__("warnings").simplefilter("ignore", RuntimeWarning)       # all-NaN frames: no capsule
        blo = np.stack([np.nanmin(np.minimum(caps[..., 0], caps[..., 2]), 1),
                        np.nanmin(np.minimum(caps[..., 1], caps[..., 3]), 1)], 1)     # (nf, 2)
        bhi = np.stack([np.nanmax(np.maximum(caps[..., 0], caps[..., 2]), 1),
                        np.nanmax(np.maximum(caps[..., 1], caps[..., 3]), 1)], 1)
        brad = np.nanmax(caps[..., 4], 1)                                           # (nf,)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    t = arr[:, 0].astype(np.int64)
    p1, p2, r = arr[:, 1:3], arr[:, 3:5], arr[:, 5]
    plo, phi = np.minimum(p1, p2), np.maximum(p1, p2)
    lbu = np.full(len(arr), np.inf)
    for dt in range(-slack, slack + 1):
        tt = t + dt
        ok = (tt >= f0) & (tt <= frames[-1])
        ix = np.clip(tt - f0, 0, nf - 1)
        lo, hi, br = blo[ix], bhi[ix], brad[ix]
        gap = np.maximum(0.0, np.maximum(lo - phi, plo - hi))
        with np.errstate(invalid="ignore"):
            lb = np.sqrt((gap * gap).sum(-1)) - r - br
        lbu = np.minimum(lbu, np.where(ok & ~np.isnan(lb), lb, np.inf))
    near = lbu <= cap + 1e-6
    best = lbu.copy()                                  # far samples: their lower bound (> cap), or inf (no capsule)
    sel = np.nonzero(near)[0]
    if len(sel):
        a = arr[sel]
        bsel = np.full(len(sel), np.inf)
        for dt in range(-slack, slack + 1):
            tt = a[:, 0].astype(np.int64) + dt
            ok = (tt >= f0) & (tt <= frames[-1])
            q = caps[np.clip(tt - f0, 0, nf - 1)]
            d = _seg_dist(a[:, None, 1:3], a[:, None, 3:5], q[..., 0:2], q[..., 2:4]) - a[:, 5:6] - q[..., 4]
            d = np.where(np.isnan(d), np.inf, d).min(1)
            bsel = np.minimum(bsel, np.where(ok, d, np.inf))
        best[sel] = bsel
    out: dict = {}
    for k, g in zip(keys, best.tolist()):
        if g != float("inf") and (k not in out or g < out[k]):
            out[k] = g
    return out


def min_gaps_exact(samples: list, hurt: dict, slack: int) -> dict:
    """min_gaps_full's result, computed exactly but only where it can matter (2026-11-10: 36 s of a 240 s cell, the
    search's biggest serial step). Per sample: an upper bound on its smallest gap (the distance between the two
    segments' first points, less both radii, over every capsule and frame), and per (sample, capsule, frame) a lower
    bound (the distance between the two segments' bounding boxes, less both radii); the exact distance (the same
    _seg_dist, element by element, so the same floats) only where the lower bound is within 1e-6 of the upper one.
    Only the capsule slots some frame uses are looked at. SSBM_GAPS_FULL=1 uses min_gaps_full."""
    import os
    if os.environ.get("SSBM_GAPS_FULL") == "1":
        return min_gaps_full(samples, hurt, slack)
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0 = frames[0]
    k = max((min(len(v), 15) for v in hurt.values()), default=0)
    if k == 0:
        return {}
    caps = np.full((frames[-1] - f0 + 1, k, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    n = len(arr)
    t = arr[:, 0].astype(np.int64)
    p1, p2, r = arr[:, 1:3], arr[:, 3:5], arr[:, 5]
    plo, phi = np.minimum(p1, p2), np.maximum(p1, p2)
    shifts = list(range(-slack, slack + 1))
    qs, oks = [], []
    for dt in shifts:
        tt = t + dt
        oks.append((tt >= f0) & (tt <= frames[-1]))
        qs.append(caps[np.clip(tt - f0, 0, len(caps) - 1)])          # (n, k, 5)
    q = np.stack(qs, 1)                                                # (n, S, k, 5)
    valid = np.stack(oks, 1)[:, :, None] & ~np.isnan(q[..., 4])       # (n, S, k)
    qa, qb, qr = q[..., 0:2], q[..., 2:4], q[..., 4]
    rad = r[:, None, None] + qr
    with np.errstate(invalid="ignore"):
        d0 = p1[:, None, None, :] - qa
        ub = np.sqrt((d0 * d0).sum(-1)) - rad
        ub = np.where(valid, ub, np.inf).min((1, 2))                   # (n,)
        qlo, qhi = np.minimum(qa, qb), np.maximum(qa, qb)
        gap = np.maximum(0.0, np.maximum(qlo - phi[:, None, None, :], plo[:, None, None, :] - qhi))
        lb = np.sqrt((gap * gap).sum(-1)) - rad
        need = valid & (lb <= ub[:, None, None] + 1e-6)
    si, di, ci = np.nonzero(need)
    best = np.full(n, np.inf)
    if len(si):
        d = _seg_dist(p1[si], p2[si], qa[si, di, ci], qb[si, di, ci]) - r[si] - qr[si, di, ci]
        np.minimum.at(best, si, d)
    out: dict = {}
    for kk, g in zip(keys, best.tolist()):
        if g != float("inf") and (kk not in out or g < out[kk]):
            out[kk] = g
    return out


def min_gaps_full(samples: list, hurt: dict, slack: int) -> dict:
    """{key: the smallest gap} over samples (key, frame t, p1x, p1y, p2x, p2y, radius): the distance from the swept
    hitbox segment p1p2 to every hurt capsule on frames t-slack .. t+slack, less both radii (numpy; the pure-Python
    loop it replaced took 1.4 s a node). A key with no capsule on its frames is absent."""
    import numpy as np
    if not samples or not hurt:
        return {}
    frames = sorted(hurt)
    f0 = frames[0]
    caps = np.full((frames[-1] - f0 + 1, 15, 5), np.nan)
    for t, lst in hurt.items():
        for i, (qa, qb, rr) in enumerate(lst[:15]):
            caps[t - f0, i] = (qa[0], qa[1], qb[0], qb[1], rr)
    keys = [x[0] for x in samples]
    arr = np.array([x[1:] for x in samples], dtype=np.float64)
    t = arr[:, 0].astype(np.int64)
    best = np.full(len(arr), np.inf)
    for dt in range(-slack, slack + 1):
        tt = t + dt
        ok = (tt >= f0) & (tt <= frames[-1])
        q = caps[np.clip(tt - f0, 0, len(caps) - 1)]                      # (n, 15, 5)
        d = _seg_dist(arr[:, None, 1:3], arr[:, None, 3:5], q[..., 0:2], q[..., 2:4]) - arr[:, 5:6] - q[..., 4]
        d = np.where(np.isnan(d), np.inf, d).min(1)
        best = np.minimum(best, np.where(ok, d, np.inf))
    out: dict = {}
    for k, g in zip(keys, best.tolist()):
        if g != float("inf") and (k not in out or g < out[k]):
            out[k] = g
    return out



# ---- airborne nodes ---------------------------------------------------------------------------------------------
# An airborne attacker's hitboxes sit at fixed offsets from its body (TopN, Fighter.cur_pos) whatever its momentum, and
# a double jump replaces its velocity outright (ftCo_JumpAerial: self_vel = stick x * air_jump_h_multiplier, jump v),
# so a double-jump follow-up's whole path from the frame before the jump is momentum-free too. Measured once per
# attacker from a fall high over FD, and checked there: the same programs from a drifting fall agree within 0.01 units
# (HitCapsule x4C, the current centre, against TopN on the same frame; x58, the previous centre, against TopN on the
# frame before, except on a hitbox's first frame where x58 = x4C). At a node the attacker's own path (holding the
# stick toward the victim from the frame it can act, as every aerial follow-up does, or away for the turned ones)
# comes from two runs, and each follow-up's hitboxes are placed on it. A neutral air's one frame with the stick let go
# (A alone) drifts it at most (air_drift_stick_mul + aerial_drift_base + aerial_friction) per frame less than the
# path: that much is added per frame after the input. Not filtered (always run): a node where the victim is hit in a
# path run (a hitbox still out) or the attacker reaches the ledge; a follow-up whose input comes after the attacker
# landed (then it is a grounded move), or a double jump with no jump left.

# the measuring fall starts this high over FD (its top blast zone is at 188): no hitbox outlives it. 150 until
# 2026-10-25, when a drifting Fox (fast faller, the drifting run starts 13 frames lower) landed before its late fair
# ended and the check below raised "depends on momentum"; 180 gives it room, and the check compares the frames both
# runs have (the still run's, started higher, are the envelope)
AIR_Y = 180.0


def air_envelope(character: str, follow_ups, workers: int = 8) -> dict:
    """{"<name>|<rel>": [[j, [[cx, cy, px, py, r], ...]], ...]} for every airborne follow-up of `character` without
    its wait (the wait only holds the stick toward the victim, as the node path run does): j frames after the step
    before the follow-up's own inputs; offsets as in the notes above (double jumps: from TopN on frame j = 0)."""
    from .. import scenario as scn
    from ..engine.followups import ALWAYS_RUN, HORIZON
    from ..engine.pool import EnginePool, Program
    from ..engine.setups import grab_scenario
    key = hashlib.sha1(json.dumps([follow_ups(1.0, False), follow_ups(-1.0, False)], sort_keys=True).encode()).hexdigest()[:12]
    path = ENV_DIR / f"{character}-air-{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["programs"]
    sc = grab_scenario(character, "Fx", "GrNLa.dat", 0.0)
    sc["players"][0].update(x=-20.0, y=AIR_Y, state={"preset": "airborne", "action_state": "ftCo_MS_Fall", "frame": 0})
    sc["players"][1]["x"] = 80.0
    sc = scn.normalize(sc)
    pres = {"still": [{"pad": {}, "frames": 1}], "drifting": [{"pad": {"StickX": -1.0}, "frames": 14}]}
    out: dict = {}
    with EnginePool(sc, workers) as pool:
        eng = pool.engines[0]
        fp, vp = pool.fps[id(eng)][0], pool.fps[id(eng)][1]
        pos = fp + L.fighter_offset("cur_pos")
        ops = [("f32", pos), ("f32", pos + 4), ("s32", fp + L.fighter_offset("ground_or_air")),
               ("f32", vp + L.fighter_offset("x1830_percent"))]
        for i in range(4):
            h = fp + HB_OFF + i * HB_SIZE
            ops += [("u32", h), ("f32", h + 0x58), ("f32", h + 0x5C), ("f32", h + 0x4C), ("f32", h + 0x50), ("f32", h + 0x1C)]
        nothing = Program("nothing", "escape", {}, steps=[{"pad": {}, "frames": 1}])
        branches = []
        for pre_name, pre in pres.items():
            for rel in (1.0, -1.0):
                for n, st in follow_ups(rel, False):
                    if " +" not in n and not n.startswith(ALWAYS_RUN):   # the ready step dropped: a fall is never "actionable" to it
                        branches.append(((pre_name, n, int(rel)), {0: Program(n, "reach", {}, steps=pre + st[1:]), 1: nothing}))
        rows = pool.run(branches, HORIZON, ops)
        got: dict = {}
        for k, tr in rows:
            pre_name, n, rel = k
            r0 = pool.step_ends[k]["0"][0]
            by = {r[0]: r for r in tr}
            frames = []
            for r in tr:
                if r[4] != tr[0][4]:
                    raise RuntimeError(f"air envelope: {character} {n} hit the far victim")
                hbs = []
                for i in range(4):
                    on, px, py, cx, cy, rad = r[5 + 6 * i: 11 + 6 * i]
                    if not on:
                        continue
                    if r[3] == 0:
                        raise RuntimeError(f"air envelope: {character} {n} landed with a hitbox out (start higher)")
                    if n.startswith("dj "):
                        b = by[r0]
                        hbs.append([cx - b[1], cy - b[2], px - b[1], py - b[2], rad])
                    else:
                        p = r if (px, py) == (cx, cy) else by[r[0] - 1]
                        hbs.append([cx - r[1], cy - r[2], px - p[1], py - p[2], rad])
                if hbs:
                    frames.append([r[0] - r0, hbs])
            got[k] = frames
        for (pre_name, n, rel), frames in got.items():
            if pre_name != "still":
                continue
            other = got[("drifting", n, rel)]
            # the drifting run starts its follow-up 13 frames lower and can land (its aerial cut short) before the
            # still run's hitboxes end: the frames both have must agree; the still run's are the envelope
            common = min(len(frames), len(other))
            worst = max((abs(a - b) for (_ja, ha), (_jb, hb) in zip(frames[:common], other[:common])
                         for x, y in zip(ha, hb) for a, b in zip(x, y)), default=0.0)
            if [j for j, _ in frames[:common]] != [j for j, _ in other[:common]] or worst > 0.01 or len(other) > len(frames):
                raise RuntimeError(f"air envelope: {character} {n} depends on momentum ({worst:.3f}, "
                                   f"{len(frames)} vs {len(other)} hitbox frames)")
            out[f"{n}|{rel}"] = frames
    ENV_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"character": character, "key": key, "programs": out}), encoding="utf-8")
    return out


def air_path_ops(fps: list, a: int, v: int) -> list:
    """Trace ops for an airborne node's path runs: the attacker's position, facing, airborne flag, motion and jumps
    used, the victim's percent and hurt capsules."""
    fa, fv = fps[a], fps[v]
    pos = fa + L.fighter_offset("cur_pos")
    ops = [("f32", pos), ("f32", pos + 4), ("f32", fa + L.fighter_offset("facing_dir")),
           ("s32", fa + L.fighter_offset("ground_or_air")), ("s32", fa + L.fighter_offset("motion_id")),
           ("u8", fa + L.fighter_offset("x1968_jumpsUsed")), ("f32", fv + L.fighter_offset("x1830_percent")),
           ("u8", fv + HURT_LEN)]
    for i in range(15):
        h = fv + HURT_OFF + i * HURT_SIZE
        ops += [("f32", h + 0x28), ("f32", h + 0x2C), ("f32", h + 0x34), ("f32", h + 0x38), ("f32", h + 0x1C)]
    return ops


def air_gaps(env: dict, paths: dict, names: list[tuple[str, float]], horizon: int, attrs: dict, cliff: set,
             slack: int = 1, cam=None, cap: float | None = None) -> dict:
    """{name: gap} for an airborne node's (follow-up name, stick sign) pairs. paths: {stick sign: (rows of a run with
    air_path_ops, the frame the attacker could act)}; attrs: the attacker's attributes (data/gt/fighters); cliff: ledge
    motion ids; cam: camera_bounds. RUN for every follow-up when the node cannot be judged, None when a follow-up has no hitbox in time."""
    # row: [frame, ax, ay, face, airborne, motion, jumps used, victim percent, n hurt, 15 x (ax, ay, bx, by, r)]
    tabs = {}
    for s, (rows, ready) in paths.items():
        if any(r[7] != rows[0][7] for r in rows) or any(r[5] in cliff for r in rows):
            return {n: RUN for n, _ in names}
        hurt = {r[0]: [((r[9 + 5 * i], r[10 + 5 * i]), (r[11 + 5 * i], r[12 + 5 * i]), r[13 + 5 * i]) for i in range(r[8])]
                for r in rows}
        if cam is not None and near_edge(hurt, cam):
            return {n: RUN for n, _ in names}
        tabs[s] = ({r[0]: r for r in rows}, hurt, ready)
    delta = attrs["air_drift_stick_mul"] + attrs["aerial_drift_base"] + attrs["aerial_friction"]
    out = {}
    pending: dict = {}                            # stick -> samples, measured together at the end
    for name, stick in names:
        by, hurt, ready = tabs[stick]
        prog, _, w = name.removeprefix("back: ").partition(" +")
        b0 = ready + int(w or 0)                      # the row before the follow-up's own inputs
        dj = prog.startswith("dj ")
        inp = b0 + (5 if prog.endswith(" late") else 0) + (1 if dj else 0)
        if any(t not in by or by[t][4] == 0 for t in range(0, inp + 2)):
            out[name] = RUN                           # landed (or the run ended) before the input: a grounded move
            continue
        if dj and by[b0][6] >= attrs["max_jumps"]:
            out[name] = RUN                           # no double jump left
            continue
        face = by[b0][3]
        widen = delta if (not dj and prog.split()[0] == "nair") else 0.0
        samples = pending.setdefault(stick, [])
        out[name] = None
        for j, hbs in env[f"{prog}|{int(round(stick * face))}"]:
            t = b0 + j
            if t > horizon:
                break
            if t not in by or t - 1 not in by:
                continue
            extra = widen * max(0, t - inp)
            for cx, cy, px, py, r in hbs:
                if dj:
                    ox, oy = by[b0][1], by[b0][2]
                    p1, p2 = (ox + face * px, oy + py), (ox + face * cx, oy + cy)
                else:
                    p1 = (by[t - 1][1] + face * px, by[t - 1][2] + py)
                    p2 = (by[t][1] + face * cx, by[t][2] + cy)
                samples.append((name, t, p1[0], p1[1], p2[0], p2[1], r + extra))
    for stick, samples in pending.items():
        got = min_gaps(samples, tabs[stick][1], slack, cap)
        for name in {x[0] for x in samples}:
            out[name] = got.get(name)
    return out


def _seg_dist(p1, p2, q1, q2):
    """Vectorised distance between segments p1p2 and q1q2 (arrays of shape (..., 2))."""
    d1, d2, r = p2 - p1, q2 - q1, p1 - q1
    a = (d1 * d1).sum(-1)
    e = (d2 * d2).sum(-1)
    f = (d2 * r).sum(-1)
    c = (d1 * r).sum(-1)
    b = (d1 * d2).sum(-1)
    den = a * e - b * b
    import numpy as np
    with np.errstate(divide="ignore", invalid="ignore"):
        s = np.where(den > 1e-9, np.clip((b * f - c * e) / den, 0.0, 1.0), 0.0)
        t = np.where(e > 1e-9, (b * s + f) / e, 0.0)
        s = np.where(t < 0, np.where(a > 1e-9, np.clip(-c / a, 0.0, 1.0), 0.0), s)
        s = np.where(t > 1, np.where(a > 1e-9, np.clip((b - c) / a, 0.0, 1.0), 0.0), s)
    t = np.clip(t, 0.0, 1.0)
    diff = p1 + d1 * s[..., None] - q1 - d2 * t[..., None]
    return np.sqrt((diff * diff).sum(-1))
